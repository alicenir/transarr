"""Pluggable LLM provider routing.

* BaseProviderAdapter: shared httpx.AsyncClient, per-provider semaphore (max_concurrency),
  sliding-window RPM limiter, exponential backoff with full jitter on 429/5xx/transport errors
  (Retry-After honoured).
* Vendors: openai, anthropic, gemini, deepseek, mistral, xai, openai_compat (Ollama, LM Studio...).
* repair_json(): markdown fences, prose around the object, trailing commas, smart quotes.
* ProviderRouter.translate_cues(): batch call -> validate -> surgical retry of failed ids only
  (N x primary, then each fallback in order) -> optional proofread pass -> per-cue outcome.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from collections import deque
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from ..config import redact
from .glossary import GlossaryContext
from .parser import strip_markup
from .validator import MAX_CPS, SourceCue, same_words, validate_batch

log = logging.getLogger(__name__)

PROMPT_VERSION = "v4"

SYSTEM_PROMPT = """You are a professional subtitle translator for film and TV.
Translate every cue in "cues" into natural, idiomatic, spoken {target_name} suitable for subtitles.

Rules:
1. Translate ALL cues into {target_name}, including cues written in languages other than the main
   source language (cues marked "lang" are foreign-language dialogue inside the show: translate them
   too, never leave them untranslated or transliterated).
2. "context_before" / "context_after" are read-only context. Do NOT translate or return them. When a
   context entry has a "translation", stay consistent with it (names, terms, tone, forms of address).
3. Keep inline tags <i> <b> <u> around the corresponding words. Keep ♪ symbols.
   Keep SDH annotations such as [door slams] or (sighs) as bracketed {target_name}.
4. Keep each cue concise (subtitle length). Use "\\n" only where a line break is natural.
   When a sentence runs over several cues, split the translation between them too: a cue never
   repeats or includes words that belong to the next cue. Choose one form, never both with a slash.
5. Keep profanity at the same intensity; do not censor. Numbers, times and codes stay as digits.
{target_rules}6. Return ONLY a JSON object, no markdown, exactly:
   {output_shape}
   with one entry per cue id in "cues", same ids, nothing else."""

FAST_LINES = """
A cue with "max" is on screen only briefly: say it in at most that many letters, keeping what matters.
A cue with "fix" failed a check last time: do what it says."""
SHAPE_PLAIN = '{"translations":[{"id":<cue id>,"text":"<translation>"}]}'
SHAPE_SPEAKERS = (
    '{"translations":[{"id":<cue id>,"by":"<speaker>","to":"<who is addressed>","text":"<translation>"}]}\n'
    '   Decide "by" and "to" first, from the conversation, then translate with the matching gender and number.\n'
    '   Use names from the character list when you know them, otherwise "man", "woman", "men", "women", "group"\n'
    '   or "?". When the context does not settle who speaks or is addressed, translate for the likelier one. If another\n'
    '   guess would need different words, also add "alt":"<the whole translation for that other guess>" and\n'
    '   "unsure":"<at most 8 plain English words saying what is unclear>". If the words stay the same, add neither.'
)

TARGET_RULES = {
    "he": (
        "   Hebrew: everyday Israeli register (not biblical/literary). Use correct grammatical gender and\n"
        "   number from context and the glossary. Transliterate names to Hebrew letters unless the glossary\n"
        "   says otherwise. No niqqud.\n"
    ),
    "ar": "   Arabic: Modern Standard Arabic unless the glossary/instructions say otherwise. Respect gender.\n",
    "fa": "   Persian: natural colloquial-but-clean register. Use Persian digits only if the source uses words.\n",
}

POLISH_PROMPT = """You are a senior {target_name} subtitle editor. You receive source cues and a {target_name} draft.
Improve fluency, grammatical agreement, punctuation and subtitle brevity WITHOUT changing meaning.
Keep tags <i> <b> <u> and ♪. Return ONLY {{"translations":[{{"id":<id>,"text":"<text>"}}]}} for the same ids."""


def system_prompt(target_lang: str, custom_instructions: str = "", background: str = "", speakers: bool = False) -> str:
    """The same for all batches of a title, so services can reuse it from their prompt cache."""
    from .. import languages

    rules = TARGET_RULES.get(languages.base(target_lang) or "", "")
    text = SYSTEM_PROMPT.format(
        target_name=languages.name(target_lang), target_rules=rules, output_shape=SHAPE_SPEAKERS if speakers else SHAPE_PLAIN
    )
    text += FAST_LINES
    if background.strip():
        text += "\n\n" + background.strip()
    if custom_instructions.strip():
        text += "\n\nAdditional instructions from the user:\n" + custom_instructions.strip()
    return text


def polish_prompt(target_lang: str) -> str:
    from .. import languages

    return POLISH_PROMPT.format(target_name=languages.name(target_lang))


# =========================================================================== JSON repair
class JSONRepairError(ValueError):
    pass


_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def _outermost(text: str, open_ch: str, close_ch: str) -> str | None:
    start = text.find(open_ch)
    if start < 0:
        return None
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return text[start:]  # unterminated: let the caller try to close it


def repair_json(raw: str) -> Any:
    if raw is None:
        raise JSONRepairError("empty response")
    text = raw.strip().lstrip("\ufeff")
    m = _FENCE.search(text)
    if m:
        text = m.group(1).strip()
    candidates = [text]
    obj = _outermost(text, "{", "}")
    if obj:
        candidates.append(obj)
    arr = _outermost(text, "[", "]")
    if arr:
        candidates.append(arr)
    for cand in candidates:
        for variant in _variants(cand):
            try:
                return json.loads(variant)
            except json.JSONDecodeError:
                continue
    raise JSONRepairError(f"could not parse model JSON: {text[:200]!r}")


def _variants(s: str):
    yield s
    fixed = _TRAILING_COMMA.sub(r"\1", s)
    yield fixed
    fixed2 = fixed.replace("\u201c", '"').replace("\u201d", '"')
    yield fixed2
    # unterminated object/array: close open brackets
    opens = fixed2.count("{") - fixed2.count("}")
    opens_a = fixed2.count("[") - fixed2.count("]")
    if opens > 0 or opens_a > 0:
        tail = fixed2.rstrip().rstrip(",")
        yield tail + "]" * max(0, opens_a) + "}" * max(0, opens)


def parse_translations(obj: Any) -> dict[int, str]:
    """Accept {"translations":[...]}, a bare list, or {"1": "..."} maps."""
    items: Any
    if isinstance(obj, dict) and "translations" in obj:
        items = obj["translations"]
    elif isinstance(obj, list):
        items = obj
    elif isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            try:
                out[int(k)] = str(v)
            except (TypeError, ValueError):
                continue
        if out:
            return out
        raise JSONRepairError("no translations key")
    else:
        raise JSONRepairError("unexpected JSON root")
    out: dict[int, str] = {}
    if isinstance(items, dict):
        items = [{"id": k, "text": v} for k, v in items.items()]
    for it in items or []:
        if not isinstance(it, dict):
            continue
        try:
            cid = int(it.get("id"))
        except (TypeError, ValueError):
            continue
        txt = it.get("text", it.get("translation"))
        if txt is None:
            continue
        out[cid] = str(txt)
    return out


def parse_notes(obj: Any) -> dict[int, dict[str, str]]:
    """The optional by / to / unsure / alt fields next to each translation."""
    items = obj.get("translations") if isinstance(obj, dict) else obj
    out: dict[int, dict[str, str]] = {}
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        try:
            cid = int(it.get("id"))
        except (TypeError, ValueError):
            continue
        notes = {k: str(it[k]).strip()[:500 if k == "alt" else 100] for k in ("by", "to", "unsure", "alt") if it.get(k) and str(it[k]).strip() not in ("?", "")}
        if notes:
            out[cid] = notes
    return out


def real_doubt(text: str, notes: dict[str, str]) -> str | None:
    """What the AI was unsure about, but only when the other guess would really read differently."""
    alt = notes.get("alt")
    return notes.get("unsure") if alt and not same_words(text, alt) else None


# what to tell the AI when a line comes back for another try
FIX_NOTES = {
    "both_forms": "Choose one form for the likelier person. No slash.",
    "repeats": "This cue and the one next to it came back with the same text. Give only the words of this cue.",
}


# =========================================================================== rate limiting
class RateLimiter:
    """Sliding 60s window, async-safe. rpm <= 0 means unlimited."""

    def __init__(self, rpm: int, clock=time.monotonic, sleep=asyncio.sleep):  # noqa: ANN001
        self.rpm = rpm
        self._hits: deque[float] = deque()
        self._lock = asyncio.Lock()
        self._clock = clock
        self._sleep = sleep

    async def acquire(self) -> None:
        if self.rpm <= 0:
            return
        while True:
            async with self._lock:
                now = self._clock()
                while self._hits and now - self._hits[0] >= 60:
                    self._hits.popleft()
                if len(self._hits) < self.rpm:
                    self._hits.append(now)
                    return
                wait = 60 - (now - self._hits[0]) + 0.01
            await self._sleep(wait)


# =========================================================================== adapters
@dataclass
class ProviderConfig:
    id: int
    name: str
    vendor: str
    model_name: str
    api_key: str | None = None
    base_url: str | None = None
    position: int = 0
    max_concurrency: int = 2
    rpm_limit: int = 60
    cost_per_1m_in: float = 0.0
    cost_per_1m_out: float = 0.0
    hurry: bool = False  # someone is waiting to watch: more requests at once than usual, beside the ordinary ones

    def in_a_hurry(self, at_once: int) -> ProviderConfig:
        """An own server (Ollama) keeps its number: more at once would make every answer slower."""
        if self.vendor == "openai_compat" or at_once <= self.max_concurrency:
            return self
        return replace(self, max_concurrency=at_once, hurry=True)

    def signature(self) -> tuple:
        return (self.vendor, self.model_name, self.api_key, self.base_url, self.max_concurrency, self.rpm_limit)


@dataclass
class Completion:
    text: str
    tokens_in: int = 0  # billed at the full input price
    tokens_out: int = 0
    tokens_cached: int = 0  # read back from the service's prompt cache, about a tenth of the price


class ProviderError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False):
        super().__init__(redact(message))
        self.status = status
        self.retryable = retryable


class StopWork(Exception):
    """Raised by a router's guard: finish what is running, start nothing new."""


class RefusedError(ProviderError):
    """The service answered but declined the content."""


class BaseProviderAdapter:
    vendor = "base"
    default_base_url = ""

    def __init__(
        self,
        cfg: ProviderConfig,
        client: httpx.AsyncClient | None = None,
        max_attempts: int = 5,
        backoff_base: float = 1.0,
        backoff_cap: float = 30.0,
        timeout: float = 120.0,
    ):
        self.cfg = cfg
        self.client = client or httpx.AsyncClient(timeout=timeout)
        self._own_client = client is None
        self.semaphore = asyncio.Semaphore(max(1, cfg.max_concurrency))
        self.limiter = RateLimiter(cfg.rpm_limit)
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self._unsupported: set[str] = set()  # optional parameters this model turned out not to accept

    @property
    def base_url(self) -> str:
        return (self.cfg.base_url or self.default_base_url).rstrip("/")

    # -- vendor hooks
    #: body fields that may be dropped when a model rejects them (named as they appear in errors)
    optional_fields: tuple[str, ...] = ()

    def build_request(self, system: str, user: str, json_mode: bool, effort: str = "low") -> tuple[str, dict, dict]:
        raise NotImplementedError

    def parse_response(self, data: dict) -> Completion:
        raise NotImplementedError

    # -- transport with retries
    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(self.backoff_cap, float(retry_after))
            except ValueError:
                pass
        # full jitter
        return random.uniform(0, min(self.backoff_cap, self.backoff_base * (2**attempt)))

    def _drop_unsupported(self, text: str) -> bool:
        """Models disagree about temperature, JSON mode and effort: learn from the error, go on without it."""
        found = [f for f in self.optional_fields if f in text and f not in self._unsupported]
        self._unsupported.update(found)
        return bool(found)

    async def complete(
        self, system: str, user: str, json_mode: bool = True, effort: str = "low", timeout: float | None = None
    ) -> Completion:
        """``effort``: how hard a thinking model should think. ``timeout``: for answers that take long."""
        url, headers, body = self.build_request(system, user, json_mode, effort)
        extra = {"timeout": timeout} if timeout else {}
        last_err: Exception | None = None
        async with self.semaphore:
            for attempt in range(self.max_attempts):
                await self.limiter.acquire()
                try:
                    sent = {k: v for k, v in body.items() if k not in self._unsupported}
                    resp = await self.client.post(url, headers=headers, json=sent, **extra)
                except httpx.TransportError as e:
                    last_err = ProviderError(f"{self.cfg.name}: transport error {type(e).__name__}", retryable=True)
                    await asyncio.sleep(self._backoff(attempt, None))
                    continue
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_err = ProviderError(
                        f"{self.cfg.name}: HTTP {resp.status_code}", status=resp.status_code, retryable=True
                    )
                    log.warning("provider %s HTTP %s (attempt %d)", self.cfg.name, resp.status_code, attempt + 1)
                    await asyncio.sleep(self._backoff(attempt, resp.headers.get("retry-after")))
                    continue
                if resp.status_code == 400 and self._drop_unsupported(resp.text):
                    log.info("%s works without %s", self.cfg.model_name, ", ".join(sorted(self._unsupported)))
                    last_err = ProviderError(f"{self.cfg.name}: HTTP 400", status=400)
                    continue
                if resp.status_code >= 400:
                    raise ProviderError(
                        f"{self.cfg.name}: HTTP {resp.status_code}: {resp.text[:300]}", status=resp.status_code
                    )
                try:
                    return self.parse_response(resp.json())
                except ProviderError:
                    raise
                except (ValueError, KeyError, IndexError, TypeError) as e:
                    raise ProviderError(f"{self.cfg.name}: malformed response ({e})") from e
        raise last_err or ProviderError(f"{self.cfg.name}: exhausted retries")

    async def aclose(self) -> None:
        if self._own_client:
            await self.client.aclose()

    # -- half-price batch jobs (results within 24 hours). Items: (custom_id, system, user).
    supports_batch = False

    async def _send(self, method: str, url: str, **kw: Any) -> httpx.Response:
        last: Exception | None = None
        for attempt in range(3):
            try:
                resp = await self.client.request(method, url, **kw)
            except httpx.TransportError as e:
                last = ProviderError(f"{self.cfg.name}: transport error {type(e).__name__}", retryable=True)
                await asyncio.sleep(self._backoff(attempt, None))
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                last = ProviderError(f"{self.cfg.name}: HTTP {resp.status_code}", status=resp.status_code, retryable=True)
                await asyncio.sleep(self._backoff(attempt, resp.headers.get("retry-after")))
                continue
            if resp.status_code >= 400:
                raise ProviderError(f"{self.cfg.name}: HTTP {resp.status_code}: {resp.text[:300]}", status=resp.status_code)
            return resp
        raise last or ProviderError(f"{self.cfg.name}: exhausted retries")

    def _answer(self, data: dict) -> Completion | ProviderError:
        try:
            return self.parse_response(data)
        except ProviderError as e:
            return e
        except (ValueError, KeyError, IndexError, TypeError) as e:
            return ProviderError(f"{self.cfg.name}: malformed response ({e})")

    async def batch_submit(self, items: list[tuple[str, str, str]]) -> dict:
        """Returns the job, as saved with the request: {"id": ..., and what the vendor needs to read it back}."""
        raise ProviderError(f"{self.cfg.name}: no batch processing")

    async def batch_state(self, job: dict) -> str:
        """running, done (results can be read, maybe only some) or failed."""
        raise ProviderError(f"{self.cfg.name}: no batch processing")

    async def batch_results(self, job: dict) -> dict[str, Completion | ProviderError]:
        raise ProviderError(f"{self.cfg.name}: no batch processing")

    async def batch_cancel(self, job: dict) -> None:
        return None


class OpenAIAdapter(BaseProviderAdapter):
    vendor = "openai"
    default_base_url = "https://api.openai.com/v1"
    supports_json_mode = True
    optional_fields = ("temperature", "response_format")

    def build_request(self, system, user, json_mode, effort="low"):
        headers = {"Content-Type": "application/json"}
        if self.cfg.api_key:
            headers["Authorization"] = f"Bearer {self.cfg.api_key}"
        body: dict[str, Any] = {
            "model": self.cfg.model_name,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.2,
        }
        if json_mode and self.supports_json_mode:
            body["response_format"] = {"type": "json_object"}
        return f"{self.base_url}/chat/completions", headers, body

    def parse_response(self, data):
        message = data["choices"][0]["message"]
        if message.get("refusal"):
            raise RefusedError(f"{self.cfg.name}: declined to translate these lines")
        usage = data.get("usage") or {}
        total = int(usage.get("prompt_tokens", 0))
        cached = min(total, int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0))
        return Completion(message["content"] or "", total - cached, int(usage.get("completion_tokens", 0)), cached)

    supports_batch = True

    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self.cfg.api_key}"} if self.cfg.api_key else {}

    async def batch_submit(self, items):
        lines = []
        for cid, system, user in items:
            _, _, body = self.build_request(system, user, True)
            body = {k: v for k, v in body.items() if k not in self._unsupported}
            lines.append(json.dumps({"custom_id": cid, "method": "POST", "url": "/v1/chat/completions", "body": body}, ensure_ascii=False))
        data = ("\n".join(lines) + "\n").encode("utf-8")
        up = await self._send("POST", f"{self.base_url}/files", headers=self._auth(),
                              files={"file": ("transarr-batch.jsonl", data, "application/jsonl")}, data={"purpose": "batch"})
        made = await self._send("POST", f"{self.base_url}/batches", headers=self._auth(), json={
            "input_file_id": up.json()["id"], "endpoint": "/v1/chat/completions", "completion_window": "24h"})
        return {"id": made.json()["id"]}

    async def batch_state(self, job):
        data = (await self._send("GET", f"{self.base_url}/batches/{job['id']}", headers=self._auth())).json()
        status = data.get("status")
        if status == "completed" or (status in ("expired", "cancelled") and data.get("output_file_id")):
            job["output"], job["errors"] = data.get("output_file_id"), data.get("error_file_id")
            return "done"
        return "failed" if status in ("failed", "expired", "cancelled") else "running"

    async def batch_results(self, job):
        out: dict[str, Completion | ProviderError] = {}
        for key in ("output", "errors"):
            if not job.get(key):
                continue
            text = (await self._send("GET", f"{self.base_url}/files/{job[key]}/content", headers=self._auth())).text
            for line in text.splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                resp = row.get("response") or {}
                if resp.get("status_code") == 200 and resp.get("body"):
                    out[row["custom_id"]] = self._answer(resp["body"])
                else:
                    err = (row.get("error") or {}).get("message") or f"HTTP {resp.get('status_code')}"
                    out[row["custom_id"]] = ProviderError(f"{self.cfg.name}: {err}")
        return out

    async def batch_cancel(self, job):
        await self._send("POST", f"{self.base_url}/batches/{job['id']}/cancel", headers=self._auth())


class OpenAICompatAdapter(OpenAIAdapter):
    """Ollama, LM Studio, vLLM, OpenRouter, DeepSeek... response_format is not universally supported,
    so JSON is enforced by prompt + repair_json instead."""

    vendor = "openai_compat"
    default_base_url = "http://localhost:11434/v1"
    supports_json_mode = False
    supports_batch = False


class AnthropicAdapter(BaseProviderAdapter):
    vendor = "anthropic"
    default_base_url = "https://api.anthropic.com/v1"
    optional_fields = ("output_config",)

    def build_request(self, system, user, json_mode, effort="low"):
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.cfg.api_key or "",
            "anthropic-version": "2023-06-01",
        }
        body = {
            "model": self.cfg.model_name,
            "max_tokens": 16000,  # thinking counts towards this
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}],
        }
        # No temperature: current Claude models reject it. They think by default; effort keeps that short.
        if re.search(r"claude-[a-z]+-5", self.cfg.model_name):
            body["output_config"] = {"effort": effort}
        return f"{self.base_url}/messages", headers, body

    def parse_response(self, data):
        if data.get("stop_reason") == "refusal":
            raise RefusedError(f"{self.cfg.name}: declined to translate these lines")
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage") or {}
        # input_tokens leaves out cached text; writing to the cache costs a quarter more than plain input
        written = int(usage.get("cache_creation_input_tokens") or 0)
        return Completion(
            text,
            int(usage.get("input_tokens", 0)) + round(written * 1.25),
            int(usage.get("output_tokens", 0)),
            int(usage.get("cache_read_input_tokens") or 0),
        )

    supports_batch = True

    async def batch_submit(self, items):
        reqs = []
        for cid, system, user in items:
            url, headers, body = self.build_request(system, user, True)
            reqs.append({"custom_id": cid, "params": {k: v for k, v in body.items() if k not in self._unsupported}})
        made = await self._send("POST", f"{self.base_url}/messages/batches", headers=headers, json={"requests": reqs})
        return {"id": made.json()["id"]}

    def _headers(self) -> dict:
        return self.build_request("", "", False)[1]

    async def batch_state(self, job):
        data = (await self._send("GET", f"{self.base_url}/messages/batches/{job['id']}", headers=self._headers())).json()
        return "done" if data.get("processing_status") == "ended" else "running"

    async def batch_results(self, job):
        text = (await self._send("GET", f"{self.base_url}/messages/batches/{job['id']}/results", headers=self._headers())).text
        out: dict[str, Completion | ProviderError] = {}
        for line in text.splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            result = row.get("result") or {}
            if result.get("type") == "succeeded":
                out[row["custom_id"]] = self._answer(result.get("message") or {})
            else:
                why = ((result.get("error") or {}).get("error") or {}).get("message") or result.get("type", "failed")
                out[row["custom_id"]] = ProviderError(f"{self.cfg.name}: {why}")
        return out

    async def batch_cancel(self, job):
        await self._send("POST", f"{self.base_url}/messages/batches/{job['id']}/cancel", headers=self._headers())


class GeminiAdapter(BaseProviderAdapter):
    vendor = "gemini"
    default_base_url = "https://generativelanguage.googleapis.com/v1beta"

    def build_request(self, system, user, json_mode, effort="low"):
        # key in a header, never in the URL (URLs end up in logs)
        headers = {"Content-Type": "application/json", "x-goog-api-key": self.cfg.api_key or ""}
        gen: dict[str, Any] = {"temperature": 0.2}
        if json_mode:
            gen["responseMimeType"] = "application/json"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": gen,
        }
        return f"{self.base_url}/models/{self.cfg.model_name}:generateContent", headers, body

    def parse_response(self, data):
        if (data.get("promptFeedback") or {}).get("blockReason"):
            raise RefusedError(f"{self.cfg.name}: declined to translate these lines")
        cand = data["candidates"][0]
        if cand.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"):
            raise RefusedError(f"{self.cfg.name}: declined to translate these lines")
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
        usage = data.get("usageMetadata") or {}
        total, cached = int(usage.get("promptTokenCount", 0)), int(usage.get("cachedContentTokenCount") or 0)
        out = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
        return Completion(text, total - cached, out, cached)

    supports_batch = True

    def _headers(self) -> dict:
        return self.build_request("", "", False)[1]

    async def batch_submit(self, items):
        reqs, order = [], []
        for cid, system, user in items:
            _, headers, body = self.build_request(system, user, True)
            reqs.append({"request": body, "metadata": {"key": cid}})
            order.append(cid)
        body = {"batch": {"display_name": "transarr", "input_config": {"requests": {"requests": reqs}}}}
        made = await self._send("POST", f"{self.base_url}/models/{self.cfg.model_name}:batchGenerateContent", headers=headers, json=body)
        return {"id": made.json()["name"], "order": order}

    async def _job(self, job: dict) -> dict:
        return (await self._send("GET", f"{self.base_url}/{job['id']}", headers=self._headers())).json()

    async def batch_state(self, job):
        data = await self._job(job)
        state = str(data.get("state") or (data.get("metadata") or {}).get("state") or "")
        if state.endswith("SUCCEEDED"):
            return "done"
        return "failed" if state.endswith(("FAILED", "CANCELLED", "EXPIRED")) else "running"

    async def batch_results(self, job):
        data = await self._job(job)
        found: Any = None
        for box in (data.get("dest"), data.get("response"), (data.get("metadata") or {}).get("output"), data.get("output")):
            if isinstance(box, dict) and "inlinedResponses" in box:
                found = box["inlinedResponses"]
                break
        if isinstance(found, dict):  # the list may sit one level further in
            found = found.get("inlinedResponses", [])
        out: dict[str, Completion | ProviderError] = {}
        for i, item in enumerate(found or []):
            cid = (item.get("metadata") or {}).get("key") or (job["order"][i] if i < len(job.get("order", [])) else None)
            if not cid:
                continue
            if item.get("response"):
                out[cid] = self._answer(item["response"])
            else:
                out[cid] = ProviderError(f"{self.cfg.name}: {(item.get('error') or {}).get('message', 'failed')}")
        return out

    async def batch_cancel(self, job):
        await self._send("POST", f"{self.base_url}/{job['id']}:cancel", headers=self._headers())


class DeepSeekAdapter(OpenAIAdapter):
    vendor = "deepseek"
    supports_batch = False
    default_base_url = "https://api.deepseek.com/v1"


class MistralAdapter(OpenAIAdapter):
    vendor = "mistral"
    supports_batch = False
    default_base_url = "https://api.mistral.ai/v1"


class XAIAdapter(OpenAIAdapter):
    vendor = "xai"
    supports_batch = False
    default_base_url = "https://api.x.ai/v1"


ADAPTERS: dict[str, type[BaseProviderAdapter]] = {
    "openai": OpenAIAdapter,
    "anthropic": AnthropicAdapter,
    "gemini": GeminiAdapter,
    "deepseek": DeepSeekAdapter,
    "mistral": MistralAdapter,
    "xai": XAIAdapter,
    "openai_compat": OpenAICompatAdapter,
}


def make_adapter(cfg: ProviderConfig, client: httpx.AsyncClient | None = None, **kw) -> BaseProviderAdapter:
    try:
        cls = ADAPTERS[cfg.vendor]
    except KeyError:
        raise ValueError(f"unknown vendor {cfg.vendor!r}") from None
    return cls(cfg, client=client, **kw)


# =========================================================================== orchestration
@dataclass
class BatchCue:
    id: int
    text: str
    duration_ms: int = 0
    lang: str | None = None
    is_secondary: bool = False
    translation: str | None = None  # known translation (used when the cue is context)


@dataclass
class CueOutcome:
    id: int
    text: str | None
    status: str  # ok|retried|flagged
    retry_count: int = 0
    flag_reason: str | None = None
    warnings: str | None = None
    service_name: str | None = None
    speaker: str | None = None
    addressee: str | None = None


@dataclass
class Usage:
    on_cost: Callable[[float], None] | None = None  # told about every charge as it happens
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    calls: int = 0
    by_service: dict[str, int] = field(default_factory=dict)

    def add(self, cfg: ProviderConfig, c: Completion) -> None:
        self.tokens_in += c.tokens_in
        self.tokens_out += c.tokens_out
        self.tokens_in += c.tokens_cached
        billed_in = c.tokens_in + 0.1 * c.tokens_cached
        cost = billed_in / 1e6 * cfg.cost_per_1m_in + c.tokens_out / 1e6 * cfg.cost_per_1m_out
        self.cost_usd += cost
        if self.on_cost:
            self.on_cost(cost)
        self.calls += 1
        self.by_service[cfg.name] = self.by_service.get(cfg.name, 0) + 1


def _room(c: BatchCue) -> dict[str, int]:
    """Fast lines carry the number of letters that can be read in their time on screen."""
    if c.duration_ms <= 0:
        return {}
    room = max(12, int(c.duration_ms / 1000 * MAX_CPS))
    return {"max": room} if len(strip_markup(c.text)) > room else {}


def build_user_prompt(
    cues: list[BatchCue],
    before: list[BatchCue],
    after: list[BatchCue],
    source_lang: str | None,
    target_lang: str,
    glossary: GlossaryContext | None,
    scenes: list[str] | None = None,
    fixes: dict[int, str] | None = None,
) -> str:
    def ctx(c: BatchCue) -> dict:
        d: dict[str, Any] = {"id": c.id, "text": c.text}
        if c.translation:
            d["translation"] = c.translation
        return d

    payload: dict[str, Any] = {
        "task": "translate_subtitles",
        "source_language": source_lang or "auto",
        "target_language": target_lang,
        "context_before": [ctx(c) for c in before],
        "cues": [
            {"id": c.id, "text": c.text, **({"lang": c.lang} if c.is_secondary and c.lang else {}), **_room(c),
             **({"fix": fixes[c.id]} if fixes and c.id in fixes else {})}
            for c in cues
        ],
        "context_after": [{"id": c.id, "text": c.text} for c in after],
    }
    if scenes:
        payload["scene_notes"] = scenes
    frag = glossary.prompt_fragment([c.text for c in cues]) if glossary else ""
    head = f"{frag}\n\n" if frag else ""
    return head + json.dumps(payload, ensure_ascii=False)


class ProviderRouter:
    """Runs the validate / surgical-retry loop over an ordered cascade of services.

    services[0] is the primary (1 + primary_retries attempts for failed cues); every following
    service is a fallback tried in order (fallback_retries attempts each, at least one).
    """

    def __init__(
        self,
        services: list[BaseProviderAdapter],
        target_lang: str = "he",
        primary_retries: int = 2,
        fallback_retries: int = 1,
        enable_polish: bool = False,
        leak_threshold: float = 0.45,
        max_line_chars: int = 42,
        custom_instructions: str = "",
        background: str = "",
        speakers: bool = False,
        scene_notes: Callable[[list[int]], list[str]] = lambda ids: [],
        guard: Callable[[], AbstractContextManager[Any]] = nullcontext,
    ):
        """``background``: what is known about the title. ``speakers``: ask who says each line to whom.

        ``guard`` surrounds every request; it raises StopWork to end the work (spending limit, pause).
        """
        self.services = services
        self.target_lang = target_lang
        self.primary_retries = primary_retries
        self.fallback_retries = max(1, fallback_retries)
        self.enable_polish = enable_polish
        self.leak_threshold = leak_threshold
        self.max_line_chars = max_line_chars
        self.system = system_prompt(target_lang, custom_instructions, background, speakers)
        self.scene_notes = scene_notes
        self.guard = guard
        self.errors: dict[int, ProviderError] = {}  # last error per service id

    @property
    def primary(self) -> BaseProviderAdapter | None:
        return self.services[0] if self.services else None

    async def _call(
        self, adapter: BaseProviderAdapter, system: str, user: str, usage: Usage
    ) -> tuple[dict[int, str], dict[int, dict[str, str]]]:
        with self.guard():
            comp = await adapter.complete(system, user)
            usage.add(adapter.cfg, comp)
        obj = repair_json(comp.text)
        return parse_translations(obj), parse_notes(obj)

    async def ask(self, system: str, user: str, usage: Usage, effort: str = "low", timeout: float | None = None) -> Any:
        """One question to the first service that answers with usable JSON."""
        last: Exception = ProviderError("no translation service configured")
        for adapter in self.services:
            try:
                with self.guard():
                    comp = await adapter.complete(system, user, effort=effort, timeout=timeout)
                    usage.add(adapter.cfg, comp)
                return repair_json(comp.text)
            except (ProviderError, JSONRepairError) as e:
                log.warning("%s could not answer: %s", adapter.cfg.name, e)
                if isinstance(e, ProviderError):
                    self.errors[adapter.cfg.id] = e
                last = e
        raise last

    # -- half-price batches: the same first prompt, sent as a job; the answers are judged the same way
    def batch_prompt(self, cues: list[BatchCue], lookup: dict[int, BatchCue], order: list[int], source_lang: str | None,
                     glossary: GlossaryContext | None, ctx_before: int, ctx_after: int) -> str:
        ids = [c.id for c in cues]
        pos = {cid: i for i, cid in enumerate(order)}
        idx = sorted(pos[i] for i in ids if i in pos)
        before, after = [], []
        if idx:
            lo, hi = idx[0], idx[-1]
            before = [lookup[order[j]] for j in range(max(0, lo - ctx_before), lo) if order[j] not in ids]
            after = [lookup[order[j]] for j in range(hi + 1, min(len(order), hi + 1 + ctx_after)) if order[j] not in ids]
        return build_user_prompt(cues, before, after, source_lang, self.target_lang, glossary, self.scene_notes(ids), {})

    def judge(self, name: str, cues: list[BatchCue], text: str, glossary: GlossaryContext | None) -> dict[int, CueOutcome]:
        """The lines of a batch answer that pass the checks. The rest stay to be translated the usual way."""
        try:
            obj = repair_json(text)
        except JSONRepairError:
            return {}
        result, notes = parse_translations(obj), parse_notes(obj)
        val = validate_batch([SourceCue(c.id, c.text, c.duration_ms) for c in cues], result, self.target_lang,
                             glossary.entries if glossary else [], self.leak_threshold, self.max_line_chars)
        out = {}
        for i, txt in val.ok.items():
            n = notes.get(i, {})
            doubt = real_doubt(txt, n)
            warn = [w for w in (val.warnings.get(i), f"unsure:{doubt}" if doubt else None) if w]
            out[i] = CueOutcome(i, txt, "ok", 0, None, "|".join(warn) or None, name, n.get("by"), n.get("to"))
        return out

    async def translate_cues(
        self,
        cues: list[BatchCue],
        context_lookup: dict[int, BatchCue] | None = None,
        all_ids: list[int] | None = None,
        source_lang: str | None = None,
        glossary: GlossaryContext | None = None,
        usage: Usage | None = None,
        ctx_before: int = 3,
        ctx_after: int = 2,
    ) -> dict[int, CueOutcome]:
        """Translate a batch; failed ids are retried on their own (with fresh context)."""
        if not self.services:
            raise ProviderError("no translation service configured")
        usage = usage if usage is not None else Usage()
        by_id = {c.id: c for c in cues}
        lookup = context_lookup or by_id
        order = all_ids or sorted(lookup)
        pos = {cid: i for i, cid in enumerate(order)}
        entries = glossary.entries if glossary else []
        outcomes: dict[int, CueOutcome] = {}
        last_text: dict[int, str] = {}
        last_reason: dict[int, str] = {}
        attempts: dict[int, int] = {c.id: 0 for c in cues}

        def context_for(ids: list[int]) -> tuple[list[BatchCue], list[BatchCue]]:
            idx = sorted(pos[i] for i in ids if i in pos)
            if not idx:
                return [], []
            lo, hi = idx[0], idx[-1]
            before = [lookup[order[j]] for j in range(max(0, lo - ctx_before), lo) if order[j] not in ids]
            after = [lookup[order[j]] for j in range(hi + 1, min(len(order), hi + 1 + ctx_after)) if order[j] not in ids]
            return before, after

        async def run(adapter: BaseProviderAdapter, ids: list[int]) -> list[int]:
            batch = [by_id[i] for i in ids]
            before, after = context_for(ids)
            notes_for_scene = self.scene_notes(ids)
            fixes = {i: note for i in ids for reason, note in FIX_NOTES.items() if reason in last_reason.get(i, "").split(",")}
            user = build_user_prompt(batch, before, after, source_lang, self.target_lang, glossary, notes_for_scene, fixes)
            try:
                result, notes = await self._call(adapter, self.system, user, usage)
            except (ProviderError, JSONRepairError) as e:
                log.warning("batch of %d failed on %s: %s", len(ids), adapter.cfg.name, e)
                if isinstance(e, ProviderError):
                    self.errors[adapter.cfg.id] = e
                refused = isinstance(e, RefusedError)
                if refused and len(ids) > 3:
                    # one line spoiled the batch: split it so the others still get through
                    half = len(ids) // 2
                    return sorted(await run(adapter, ids[:half]) + await run(adapter, ids[half:]))
                for i in ids:
                    last_reason[i] = "refused" if refused else "service_error" if isinstance(e, ProviderError) else "bad_json"
                return ids
            val = validate_batch(
                [SourceCue(c.id, c.text, c.duration_ms) for c in batch],
                result,
                self.target_lang,
                entries,
                self.leak_threshold,
                self.max_line_chars,
            )
            for i, txt in val.ok.items():
                n = notes.get(i, {})
                doubt = real_doubt(txt, n)
                warn = [w for w in (val.warnings.get(i), f"unsure:{doubt}" if doubt else None) if w]
                outcomes[i] = CueOutcome(
                    i, txt, "ok" if attempts[i] == 0 else "retried", attempts[i], None, "|".join(warn) or None,
                    adapter.cfg.name, n.get("by"), n.get("to"),
                )
            for i, reason in val.failed.items():
                last_reason[i] = reason
                if result.get(i):
                    last_text[i] = result[i]
            return sorted(val.failed)

        pending = await run(self.services[0], [c.id for c in cues])
        plan = [self.services[0]] * self.primary_retries
        plan += [s for s in self.services[1:] for _ in range(self.fallback_retries)]
        for adapter in plan:
            if not pending:
                break
            for i in pending:
                attempts[i] += 1
            try:
                pending = await run(adapter, pending)
            except StopWork:
                return outcomes  # keep what is done; the rest stays untranslated for next time
        for i in pending:
            outcomes[i] = CueOutcome(i, last_text.get(i), "flagged", attempts[i], last_reason.get(i, "unknown"))

        if self.enable_polish:
            await self._polish(outcomes, by_id, usage, entries)
        return outcomes

    async def _polish(self, outcomes: dict[int, CueOutcome], by_id: dict[int, BatchCue], usage: Usage, entries) -> None:  # noqa: ANN001
        good = [o for o in outcomes.values() if o.status in ("ok", "retried") and o.text]
        if not good or not self.services:
            return
        payload = {"cues": [{"id": o.id, "source": by_id[o.id].text, "draft": o.text} for o in good]}
        try:
            result, _ = await self._call(
                self.services[0], polish_prompt(self.target_lang), json.dumps(payload, ensure_ascii=False), usage
            )
        except (ProviderError, JSONRepairError) as e:
            log.info("proofread pass skipped: %s", e)
            return
        val = validate_batch(
            [SourceCue(o.id, by_id[o.id].text, by_id[o.id].duration_ms) for o in good],
            result,
            self.target_lang,
            entries,
            self.leak_threshold,
            self.max_line_chars,
        )
        for i, txt in val.ok.items():
            outcomes[i].text = txt  # only accept proofread text that still validates


# =========================================================================== registry
class AdapterRegistry:
    """Keeps one adapter per service so semaphores / rate limiters are shared across requests."""

    def __init__(self, client: httpx.AsyncClient | None = None, **adapter_kw):
        self._client = client
        self._adapters: dict[tuple[int, str, bool], tuple[tuple, BaseProviderAdapter]] = {}  # a title may ask for another model
        self._adapter_kw = adapter_kw

    def get(self, cfg: ProviderConfig) -> BaseProviderAdapter:
        key = (cfg.id, cfg.model_name, cfg.hurry)
        cached = self._adapters.get(key)
        if cached and cached[0] == cfg.signature():
            cached[1].cfg = cfg  # cost fields / name may change freely
            return cached[1]
        adapter = make_adapter(cfg, client=self._client, **self._adapter_kw)
        twin = self._adapters.get((cfg.id, cfg.model_name, not cfg.hurry))
        if twin and twin[1].cfg.rpm_limit == cfg.rpm_limit:
            adapter.limiter = twin[1].limiter  # the requests a minute count together
        self._adapters[key] = (cfg.signature(), adapter)
        return adapter

    def router_for(self, configs: list[ProviderConfig], target_lang: str, **kw) -> ProviderRouter:
        ordered = sorted(configs, key=lambda c: c.position)
        return ProviderRouter([self.get(c) for c in ordered], target_lang, **kw)

    async def aclose(self) -> None:
        for _, a in self._adapters.values():
            await a.aclose()
        self._adapters.clear()
