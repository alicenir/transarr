"""The optional "Translated by TransAI with ..." line at the start of a subtitle. Pure, no I/O."""
from __future__ import annotations

import re

from .. import languages

# {} is the model's name; without a known model only the first line is used
TEXTS = {
    "he": ("תורגם על ידי TransAI", "באמצעות {}"),
    "ar": ("ترجمة TransAI", "باستخدام {}"),
    "ru": ("Перевод: TransAI", "Модель: {}"),
    "fr": ("Traduit par TransAI", "avec {}"),
    "es": ("Traducido por TransAI", "con {}"),
    "pt": ("Traduzido por TransAI", "com {}"),
    "it": ("Tradotto da TransAI", "con {}"),
    "de": ("Übersetzt von TransAI", "mit {}"),
}
ENGLISH = ("Translated by TransAI", "with {}")
SHORTEST, LONGEST, APART = 2500, 5000, 200  # ms on screen, and between this and a spoken line
_NAMES = {"gpt": "GPT", "glm": "GLM", "deepseek": "DeepSeek", "ai": "AI"}


def model_name(model: str | None) -> str:
    """"claude-haiku-5-5" -> "Claude Haiku 5.5"."""
    bare = (model or "").rsplit("/", 1)[-1].split(":", 1)[0]
    if bare in ("", "none"):
        return ""
    bare = re.sub(r"-(\d{8}|latest)$", "", bare)
    bare = re.sub(r"(?<=\d)-(?=\d)", ".", bare)
    words = [_NAMES.get(w.lower()) or (w[:1].upper() + w[1:]) for w in re.split(r"[-_ ]+", bare) if w]
    return " ".join(words)


def credit_text(target_lang: str, model: str | None) -> str:
    who, using = TEXTS.get(languages.base(target_lang) or "", ENGLISH)
    name = model_name(model)
    return f"{who}\n{using.format(name)}" if name else who


def free_slot(times: list[tuple[int, int]]) -> tuple[int, int]:
    """The first moment nobody speaks for long enough, so the credit never covers a line. In milliseconds."""
    free = 1000
    for start, end in sorted(times):
        if start - APART - free >= SHORTEST:
            return free, min(free + LONGEST, start - APART)
        free = max(free, end + APART)
    return free, free + LONGEST
