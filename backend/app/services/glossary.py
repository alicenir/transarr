"""Glossary: fixed translations for names/terms, global or per show/movie, hashed into cache keys."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import languages
from ..models import GlossaryTerm
from .parser import strip_markup
from .validator import GlossaryEntry

NO_GLOSSARY_HASH = "none"


@dataclass
class GlossaryContext:
    target_lang: str = "he"
    terms: list[dict] = field(default_factory=list)  # source_term, target_term, case_sensitive, notes
    hash: str = NO_GLOSSARY_HASH

    @property
    def entries(self) -> list[GlossaryEntry]:
        return [GlossaryEntry(t["source_term"], t["target_term"], bool(t.get("case_sensitive"))) for t in self.terms]

    def relevant_terms(self, texts: list[str]) -> list[dict]:
        blob = "\n".join(strip_markup(t) for t in texts)
        out = []
        for t in self.terms:
            src = t["source_term"]
            if not src:
                continue
            flags = 0 if t.get("case_sensitive") else re.I
            if re.search(rf"(?<!\w){re.escape(src)}(?!\w)", blob, flags):
                out.append(t)
        return out

    def prompt_fragment(self, texts: list[str]) -> str:
        terms = self.relevant_terms(texts)
        if not terms:
            return ""
        lines = [f"Mandatory glossary (use these exact {languages.name(self.target_lang)} renderings):"]
        for t in terms:
            note = f" — {t['notes']}" if t.get("notes") else ""
            lines.append(f"- {t['source_term']} → {t['target_term']}{note}")
        return "\n".join(lines)


def compute_hash(terms: list[dict]) -> str:
    if not terms:
        return NO_GLOSSARY_HASH
    canon = sorted([t["source_term"], t["target_term"], bool(t.get("case_sensitive"))] for t in terms)
    return hashlib.sha256(json.dumps(canon, ensure_ascii=False).encode()).hexdigest()


def build_context(target_lang: str, rows: list[GlossaryTerm]) -> GlossaryContext:
    """Scoped terms override global ones with the same source term."""
    chosen: dict[str, GlossaryTerm] = {}
    for r in sorted(rows, key=lambda r: (r.show_id is not None or r.movie_id is not None, r.target_lang is not None)):
        if r.target_lang and not languages.same_language(r.target_lang, target_lang):
            continue
        chosen[r.source_term.lower()] = r
    terms = [
        {"source_term": r.source_term, "target_term": r.target_term, "case_sensitive": r.case_sensitive, "notes": r.notes}
        for r in chosen.values()
    ]
    return GlossaryContext(target_lang, terms, compute_hash(terms))


async def load_glossary(
    session: AsyncSession, target_lang: str, show_id: int | None = None, movie_id: int | None = None
) -> GlossaryContext:
    scope = [(GlossaryTerm.show_id.is_(None)) & (GlossaryTerm.movie_id.is_(None))]
    if show_id:
        scope.append(GlossaryTerm.show_id == show_id)
    if movie_id:
        scope.append(GlossaryTerm.movie_id == movie_id)
    rows = list((await session.execute(select(GlossaryTerm).where(or_(*scope)))).scalars())
    return build_context(target_lang, rows)
