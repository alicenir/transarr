"""Which subtitle to translate from, and which target languages are missing. Pure, no I/O.

Works on anything shaped like ``models.Subtitle`` (kind, lang, caption, valid, created_by_us, fmt).
"""
from __future__ import annotations

from typing import Protocol

from .. import languages


class SubLike(Protocol):
    kind: str
    lang: str | None
    caption: str
    valid: bool
    created_by_us: bool
    fmt: str | None
    path: str


def _is_target(lang: str | None, targets: list[str]) -> bool:
    return any(languages.same_language(lang, t) for t in targets)


def pick_source(
    subs: list[SubLike],
    source_langs: list[str],
    target_langs: list[str],
    prefer_non_sdh: bool = True,
    use_embedded: bool = True,
) -> SubLike | None:
    """Best usable source: first source language (priority order) that has a subtitle.

    Within a language: sidecar before embedded (reading a track means reading the whole video, minutes
    on a NAS), full before SDH (when ``prefer_non_sdh``), SRT before other formats. Forced-only tracks, image (PGS/VobSub) tracks, target-language files and
    files we produced ourselves are never sources. A sidecar without a language code is the last
    resort (detection at translation time decides what it really is).
    """
    usable = [
        s
        for s in subs
        if s.kind in ("sidecar", "embedded")
        and (use_embedded or s.kind == "sidecar")
        and s.caption not in ("forced", "dual")
        and not s.created_by_us
        and not _is_target(s.lang, target_langs)
    ]

    def rank(s: SubLike) -> tuple:
        return (
            s.kind == "embedded",
            (s.caption == "sdh") if prefer_non_sdh else False,
            (s.fmt or "").lower() not in ("srt", "subrip"),
            s.path,
        )

    for lang in source_langs:
        matching = [s for s in usable if s.lang and languages.same_language(s.lang, lang)]
        if matching:
            return sorted(matching, key=rank)[0]
    unknown = [s for s in usable if s.lang is None and s.kind == "sidecar"]
    return sorted(unknown, key=rank)[0] if unknown else None


def pick_forced_source(subs: list[SubLike], source_langs: list[str], use_embedded: bool = True) -> SubLike | None:
    """A subtitle with only the lines spoken in another language (en.forced.srt, or a forced track)."""
    usable = [
        s for s in subs
        if s.caption == "forced" and not s.created_by_us and (s.kind == "sidecar" or (use_embedded and s.kind == "embedded"))
    ]
    for lang in source_langs:
        matching = [s for s in usable if s.lang and languages.same_language(s.lang, lang)]
        if matching:
            return sorted(matching, key=lambda s: (s.kind == "embedded", s.path))[0]
    return None


def has_forced(subs: list[SubLike], target: str) -> bool:
    return any(s.kind == "sidecar" and s.caption == "forced" and languages.same_language(s.lang, target) for s in subs)


def target_state(subs: list[SubLike], target: str, count_embedded: bool = False) -> str:
    """have | invalid | forced_only | missing for one target language.

    Only a separate file counts, unless ``count_embedded``: a track inside the video can't be fixed or
    replaced, and to someone who deleted the file it looks like a translation that isn't there.
    """
    kinds = ("sidecar", "embedded") if count_embedded else ("sidecar",)
    # a two-language file is extra: it never stands in for the subtitle itself
    mine = [s for s in subs if s.kind in kinds and s.caption != "dual" and languages.same_language(s.lang, target)]
    if any(s.valid and s.caption != "forced" for s in mine):
        return "have"
    if any(not s.valid for s in mine):
        return "invalid"
    if mine:
        return "forced_only"
    return "missing"


def in_video(subs: list[SubLike], target: str) -> bool:
    """The video itself carries a full text track in this language."""
    return any(s.kind == "embedded" and s.caption != "forced" and languages.same_language(s.lang, target) for s in subs)


def missing_targets(
    subs: list[SubLike], targets: list[str], first_only: bool = False, count_embedded: bool = False
) -> list[str]:
    """Targets that still need a translation.

    ``first_only``: any existing target-language subtitle counts as done; otherwise only the first
    target is produced.
    """
    states = {t: target_state(subs, t, count_embedded) for t in targets}
    if first_only:
        return [] if any(v == "have" for v in states.values()) else targets[:1]
    return [t for t in targets if states[t] != "have"]
