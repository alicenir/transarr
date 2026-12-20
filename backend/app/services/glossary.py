"""Glossary loading, hashing (for cache keys) and prompt fragments."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Glossary
from .parser import strip_markup
from .validator import GlossaryEntry

NO_GLOSSARY_HASH = "none"
_GENDER_HE = {"m": "זכר", "f": "נקבה", "plural": "רבים", "neutral": "ניטרלי"}


@dataclass
class GlossaryContext:
    id: int | None = None
    title: str | None = None
    tone_notes: str | None = None
    terms: list[dict] = field(default_factory=list)  # source_term, hebrew_term, gender, case_sensitive, notes
    hash: str = NO_GLOSSARY_HASH

    @property
    def entries(self) -> list[GlossaryEntry]:
        return [GlossaryEntry(t["source_term"], t["hebrew_term"], bool(t.get("case_sensitive"))) for t in self.terms]

    def relevant_terms(self, texts: list[str]) -> list[dict]:
        blob = "\n".join(strip_markup(t) for t in texts)
        out = []
        for t in self.terms:
            src = t["source_term"]
            if not src:
                continue
            flags = 0 if t.get("case_sensitive") else re.I
            # word-ish boundary that also works for non-Latin scripts
            if re.search(rf"(?<!\w){re.escape(src)}(?!\w)", blob, flags):
                out.append(t)
        return out

    def prompt_fragment(self, texts: list[str]) -> str:
        lines = []
        if self.tone_notes:
            lines.append(f"Tone / style notes for this title: {self.tone_notes.strip()}")
        terms = self.relevant_terms(texts)
        if terms:
            lines.append("Mandatory glossary (use these exact Hebrew renderings; respect grammatical gender):")
            for t in terms:
                g = f" [{_GENDER_HE.get(t.get('gender') or '', t.get('gender'))}]" if t.get("gender") else ""
                note = f" — {t['notes']}" if t.get("notes") else ""
                lines.append(f"- {t['source_term']} → {t['hebrew_term']}{g}{note}")
        return "\n".join(lines)


def compute_hash(tone_notes: str | None, terms: list[dict]) -> str:
    canon = {
        "tone": (tone_notes or "").strip(),
        "terms": sorted(
            [
                [t["source_term"], t["hebrew_term"], t.get("gender") or "", bool(t.get("case_sensitive"))]
                for t in terms
            ]
        ),
    }
    if not canon["tone"] and not canon["terms"]:
        return NO_GLOSSARY_HASH
    return hashlib.sha256(json.dumps(canon, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def context_from_model(g: Glossary | None) -> GlossaryContext:
    if g is None:
        return GlossaryContext()
    terms = [
        {
            "source_term": t.source_term,
            "hebrew_term": t.hebrew_term,
            "gender": t.gender,
            "case_sensitive": t.case_sensitive,
            "notes": t.notes,
        }
        for t in g.terms
    ]
    return GlossaryContext(g.id, g.title, g.tone_notes, terms, compute_hash(g.tone_notes, terms))


async def load_glossary(session: AsyncSession, glossary_id: int | None) -> GlossaryContext:
    if not glossary_id:
        return GlossaryContext()
    g = await session.get(Glossary, glossary_id)
    return context_from_model(g)


async def find_by_external_id(session: AsyncSession, external_id: str | None) -> Glossary | None:
    if not external_id:
        return None
    res = await session.execute(select(Glossary).where(Glossary.external_id == external_id.lower()))
    return res.scalar_one_or_none()
