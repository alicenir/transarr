"""What the translator knows about a title: plot, characters and their gender, scenes, tone.

English hides who is speaking to whom, Hebrew can't. Three levels:

* ``quick``  the lines just before and after.
* ``scene``  batches follow whole conversations, plus the names, characters and tone saved for the title.
* ``full``   the AI reads the complete subtitle once, writes down the story, who everyone is and who talks
  to whom in each scene, and every batch is translated with that at hand.

What the AI finds is saved per movie or show and can be edited. Edited parts are never overwritten.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import languages
from ..models import GlossaryTerm, Story, TranslationLine
from .parser import strip_markup
from .router import TARGET_RULES, ProviderRouter, Usage
from .validator import MAX_CPS, SourceCue, validate_cue

log = logging.getLogger(__name__)

LEVELS = ("quick", "scene", "full")
REGISTERS = {
    "everyday": "Everyday speech, the way people talk today.",
    "slang": "Street slang and very casual speech.",
    "formal": "Formal, correct speech.",
    "period": "Slightly archaic speech that fits a period or fantasy setting, still easy to read.",
}
SWEARING = {"keep": "Keep swearing as strong as the original.", "soften": "Soften swearing."}
GENDERS = {"f": "she", "m": "he", "group": "a group", "unknown": "gender unknown"}
SCENE_GAP_MS = 4000


@dataclass
class StoryContext:
    level: str = "scene"
    summary: str = ""
    episode_summary: str = ""
    characters: list[dict] = field(default_factory=list)
    register: str = "everyday"
    swearing: str = "keep"
    scenes: list[dict] = field(default_factory=list)  # {"from": id, "to": id, "who": text}

    def background(self) -> str:
        """The part of the prompt that is the same for every batch of the title."""
        out = []
        if self.level != "quick":
            if self.summary:
                out.append(f"The story: {self.summary}")
            if self.episode_summary:
                out.append(f"This episode: {self.episode_summary}")
            if self.characters:
                out.append("Characters (use these names, and the right gender when they speak or are spoken to):")
                out += [f"- {self._describe(c)}" for c in self.characters]
        # tone is the user's choice, so it counts at every level
        if self.register != "everyday":
            out.append(f"Tone: {REGISTERS[self.register]}")
        if self.swearing != "keep":
            out.append(SWEARING[self.swearing])
        return "About this title (background, never translate it):\n" + "\n".join(out) if out else ""

    @staticmethod
    def _describe(c: dict) -> str:
        name = c["name"] + (f" / {', '.join(c['aliases'])}" if c.get("aliases") else "")
        target = f" = {c['target_name']}" if c.get("target_name") else ""
        note = f", {c['note']}" if c.get("note") else ""
        return f"{name}{target} ({GENDERS.get(c.get('gender') or 'unknown', 'gender unknown')}{note})"

    def notes_for(self, ids: list[int]) -> list[str]:
        """Who talks to whom around these lines."""
        if self.level != "full" or not ids:
            return []
        lo, hi = min(ids), max(ids)
        return [f"{s['from']}-{s['to']}: {s['who']}" for s in self.scenes if s["from"] <= hi and s["to"] >= lo]

    @property
    def hash(self) -> str:
        """Part of the cache key: a line translated with other knowledge may come out differently."""
        text = self.background()
        if self.level != "quick":
            text = "scene\n" + text
        return hashlib.sha256(text.encode()).hexdigest() if text else ""


# ============================================================================ batches (pure)
def split_batches(lines: list[TranslationLine], size: int, by_scene: bool) -> list[list[TranslationLine]]:
    """Batches of at most ``size`` lines. ``by_scene`` prefers to cut where nobody speaks for a while."""
    if not by_scene:
        return [lines[i : i + size] for i in range(0, len(lines), size)]

    def silence(batch: list[TranslationLine], i: int) -> int:
        return batch[i].start_ms - batch[i - 1].end_ms

    out: list[list[TranslationLine]] = []
    rest = list(lines)
    while len(rest) > size:
        first = max(1, size // 2)
        # a real pause as late as possible, otherwise the longest silence in the second half
        pauses = [i for i in range(first, size + 1) if silence(rest, i) >= SCENE_GAP_MS]
        cut = pauses[-1] if pauses else max(range(first, size + 1), key=lambda i: silence(rest, i))
        out.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        out.append(rest)
    return out


# ============================================================================ storage
async def _row(session: AsyncSession, target: str, column: str, owner_id: int) -> Story | None:
    q = select(Story).where(getattr(Story, column) == owner_id, Story.target_lang == target)
    return (await session.execute(q)).scalars().first()


async def get_or_create(session: AsyncSession, target: str, column: str, owner_id: int) -> Story:
    row = await _row(session, target, column, owner_id)
    if row is None:
        row = Story(target_lang=target, summary="", characters_json="[]", scenes_json="[]", register="everyday",
                    swearing="keep", summary_edited=False)
        setattr(row, column, owner_id)
        session.add(row)
        await session.flush()
    return row


async def load(
    session: AsyncSession, target: str, level: str, movie_id: int | None = None, show_id: int | None = None,
    episode_id: int | None = None,
) -> StoryContext:
    ctx = StoryContext(level=level)
    title = None
    if movie_id:
        title = await _row(session, target, "movie_id", movie_id)
    elif show_id:
        title = await _row(session, target, "show_id", show_id)
    if title is not None:
        ctx.summary, ctx.register, ctx.swearing = title.summary, title.register, title.swearing
        ctx.characters = json.loads(title.characters_json)
        ctx.scenes = json.loads(title.scenes_json)
    if episode_id:
        ep = await _row(session, target, "episode_id", episode_id)
        ctx.episode_summary = ep.summary if ep else ""
        ctx.scenes = json.loads(ep.scenes_json) if ep else []
    return ctx


async def already_read(session: AsyncSession, target: str, movie_id: int | None, episode_id: int | None) -> bool:
    column, owner = ("movie_id", movie_id) if movie_id else ("episode_id", episode_id)
    if not owner:
        return True  # a loose file: nowhere to keep the notes
    row = await _row(session, target, column, owner)
    return row is not None and row.read_at is not None


# ============================================================================ reading the whole film
READ_PROMPT = """You prepare background notes for a team translating the subtitles of a {kind} into {target_name}.
Read the complete subtitle file. Each line is "id|text". Return ONLY a JSON object:
{{"summary": "<the story in 3 to 5 plain English sentences: who, relationships, how they talk to each other>",
 "characters": [{{"name": "<as written>", "aliases": ["<nicknames>"], "target_name": "<the name in {target_name} letters>",
   "gender": "f|m|group|unknown", "note": "<role or relationship, at most 8 words, English>"}}],
 "terms": [{{"source": "<place, organisation, invented word or running joke>", "target": "<{target_name}>"}}],
 "scenes": [{{"from": <first id>, "to": <last id>, "who": "<who speaks to whom, at most 15 words>"}}]}}

- Gender decides verb and adjective forms in {target_name}. Work it out from he/she, sir/ma'am, names and
  relationships. Use "unknown" rather than guessing.
- Characters: everyone who speaks or is spoken to more than once, most important first, at most 30.
- Terms: only words that must be translated the same way every time, at most 25. No ordinary words, no character names.
- Scenes: cover the whole file in order. Start a new scene when the place or the people change."""


def clean_characters(raw: Any) -> list[dict]:
    out, seen = [], set()
    for c in raw if isinstance(raw, list) else []:
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            continue
        name = str(c["name"]).strip()[:100]
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        gender = str(c.get("gender") or "unknown").lower()
        aliases = c.get("aliases") if isinstance(c.get("aliases"), list) else []
        out.append({
            "name": name,
            "aliases": [str(a).strip()[:60] for a in aliases if str(a).strip()][:5],
            "target_name": str(c.get("target_name") or "").strip()[:100],
            "gender": gender if gender in GENDERS else "unknown",
            "note": str(c.get("note") or "").strip()[:120],
            **({"edited": True} if c.get("edited") is True else {}),
        })
    return out[:60]


def merge_characters(old: list[dict], new: list[dict]) -> list[dict]:
    """New findings fill gaps; what is already known, and anything the user edited, stays as it is."""
    out = [dict(c) for c in old]
    index = {n.lower(): c for c in out for n in [c["name"], *c.get("aliases", [])]}
    for c in new:
        known = index.get(c["name"].lower())
        if known is None:
            out.append(c)
            index[c["name"].lower()] = c
        elif not known.get("edited"):
            for key in ("target_name", "note"):
                known[key] = known.get(key) or c[key]
            if known.get("gender", "unknown") == "unknown":
                known["gender"] = c["gender"]
    return out


def clean_scenes(raw: Any, last_id: int) -> list[dict]:
    out = []
    for sc in raw if isinstance(raw, list) else []:
        try:
            a, b = int(sc["from"]), int(sc["to"])
        except (TypeError, KeyError, ValueError):
            continue
        if 0 < a <= b and a <= last_id and str(sc.get("who") or "").strip():
            out.append({"from": a, "to": min(b, last_id), "who": str(sc["who"]).strip()[:200]})
    return out


async def read_title(
    session: AsyncSession, router: ProviderRouter, usage: Usage, target: str, lines: list[TranslationLine],
    movie_id: int | None = None, show_id: int | None = None, episode_id: int | None = None,
) -> None:
    """Let the AI read the whole subtitle and save what it learns."""
    column, owner = ("movie_id", movie_id) if movie_id else ("show_id", show_id)
    if not owner or not lines:
        return
    title = await get_or_create(session, target, column, owner)
    known = json.loads(title.characters_json)
    system = READ_PROMPT.format(kind="movie" if movie_id else "TV episode", target_name=languages.name(target))
    script = "\n".join(f"{ln.position}|{' '.join(strip_markup(ln.source).split())}" for ln in lines)
    head: dict[str, Any] = {"task": "read_story"}
    if known or title.summary:
        head["already_known"] = {
            "summary": title.summary,
            "characters": [{k: c.get(k) for k in ("name", "target_name", "gender", "note")} for c in known],
        }
    await session.commit()  # never hold the database while waiting for the AI
    user = json.dumps(head, ensure_ascii=False) + "\n\n" + script
    data = await router.ask(system, user, usage, effort="medium", timeout=600)
    if not isinstance(data, dict):
        raise ValueError("the notes came back in the wrong shape")

    now = datetime.now(timezone.utc)
    await session.refresh(title)  # the user may have edited it meanwhile
    known = json.loads(title.characters_json)
    title.characters_json = json.dumps(merge_characters(known, clean_characters(data.get("characters"))), ensure_ascii=False)
    summary = str(data.get("summary") or "").strip()[:2000]
    plot = title
    if episode_id:
        plot = await get_or_create(session, target, "episode_id", episode_id)
        if not title.summary and not title.summary_edited:
            title.summary = summary
        title.read_at = now
    if not plot.summary_edited:
        plot.summary = summary
    plot.scenes_json = json.dumps(clean_scenes(data.get("scenes"), lines[-1].position), ensure_ascii=False)
    plot.read_at = now
    await _add_terms(session, data.get("terms"), target, movie_id, show_id)
    await session.commit()


async def _add_terms(session: AsyncSession, raw: Any, target: str, movie_id: int | None, show_id: int | None) -> None:
    scope = (GlossaryTerm.movie_id == movie_id) if movie_id else (GlossaryTerm.show_id == show_id)
    everywhere = GlossaryTerm.movie_id.is_(None) & GlossaryTerm.show_id.is_(None)
    have = {t.lower() for (t,) in await session.execute(select(GlossaryTerm.source_term).where(scope | everywhere))}
    for t in (raw if isinstance(raw, list) else [])[:25]:
        if not isinstance(t, dict):
            continue
        source, translated = str(t.get("source") or "").strip()[:300], str(t.get("target") or "").strip()[:300]
        if source and translated and source.lower() not in have:
            have.add(source.lower())
            session.add(GlossaryTerm(source_term=source, target_term=translated, target_lang=target,
                                     movie_id=movie_id, show_id=None if movie_id else show_id))


# ============================================================================ fixing one line
FIXES = {
    "shorter": "Make it clearly shorter so it can be read in {seconds} seconds (at most {letters} letters). Keep the meaning.",
    "casual": "Make it more casual, the way people really talk.",
    "formal": "Make it more formal.",
    "speaker_f": "The speaker is a woman.",
    "speaker_m": "The speaker is a man.",
    "to_f": "It is said to a woman.",
    "to_m": "It is said to a man.",
    "to_women": "It is said to several women.",
    "to_group": "It is said to several people.",
    "again": "The current translation is not good. Write a different, more natural one.",
}
FIX_PROMPT = """You fix one subtitle line in {target_name}. The lines around it are only there for context.
Follow the instruction and keep everything else about the line. Keep tags <i> <b> <u> and ♪.
{rules}Return ONLY {{"text": "<the new line>"}}"""


async def suggest_fix(
    router: ProviderRouter, usage: Usage, line: TranslationLine, around: list[TranslationLine], kind: str, background: str = ""
) -> str:
    target = router.target_lang
    seconds = max(0.5, (line.end_ms - line.start_ms) / 1000)
    system = FIX_PROMPT.format(target_name=languages.name(target), rules=TARGET_RULES.get(languages.base(target) or "", ""))
    if background:
        system += "\n\n" + background
    user = json.dumps({
        "task": "fix_line",
        "around": [{"source": x.source, "translation": x.target} for x in around if x.id != line.id],
        "line": {"source": line.source, "translation": line.target, "speaker": line.speaker, "to": line.addressee},
        "instruction": FIXES[kind].format(seconds=f"{seconds:.1f}", letters=int(seconds * MAX_CPS)),
    }, ensure_ascii=False)
    data = await router.ask(system, user, usage)
    text = data.get("text") if isinstance(data, dict) else None
    check = validate_cue(SourceCue(line.position, line.source, line.end_ms - line.start_ms), str(text) if text else None, target)
    unusable = {r.split(":")[0] for r in check.reasons} & {"missing_id", "empty", "wrong_script", "leak"}
    if not check.text or unusable:
        raise ValueError("The service did not come up with a usable line. Try again.")
    return check.text
