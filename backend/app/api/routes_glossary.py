"""Glossary terms: global, or scoped to one show / movie, optionally per target language."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import languages
from ..deps import Authed, get_db
from ..models import GlossaryTerm, Movie, Show

router = APIRouter(prefix="/api/glossary", tags=["glossary"], dependencies=[Authed])


class TermIn(BaseModel):
    source_term: str = Field(min_length=1, max_length=300)
    target_term: str = Field(min_length=1, max_length=300)
    target_lang: str | None = None
    show_id: int | None = None
    movie_id: int | None = None
    notes: str | None = Field(None, max_length=500)
    case_sensitive: bool = False


def view(t: GlossaryTerm, names: dict | None = None) -> dict:
    scope = "global"
    if t.show_id:
        scope = f"show:{t.show_id}"
    elif t.movie_id:
        scope = f"movie:{t.movie_id}"
    return {
        "id": t.id,
        "source_term": t.source_term,
        "target_term": t.target_term,
        "target_lang": t.target_lang,
        "show_id": t.show_id,
        "movie_id": t.movie_id,
        "scope": scope,
        "scope_title": (names or {}).get(scope),
        "notes": t.notes,
        "case_sensitive": t.case_sensitive,
    }


async def _apply(session: AsyncSession, t: GlossaryTerm, body: TermIn) -> None:
    if body.show_id and body.movie_id:
        raise HTTPException(422, "a term belongs to a show or a movie, not both")
    if body.show_id and not await session.get(Show, body.show_id):
        raise HTTPException(404, "show not found")
    if body.movie_id and not await session.get(Movie, body.movie_id):
        raise HTTPException(404, "movie not found")
    lang = None
    if body.target_lang:
        lang = languages.normalize(body.target_lang)
        if not lang:
            raise HTTPException(422, "unknown language")
    t.source_term, t.target_term = body.source_term.strip(), body.target_term.strip()
    t.target_lang, t.show_id, t.movie_id = lang, body.show_id, body.movie_id
    t.notes, t.case_sensitive = (body.notes or None), body.case_sensitive


@router.get("")
async def list_terms(show_id: int | None = None, movie_id: int | None = None, session: AsyncSession = Depends(get_db)):
    q = select(GlossaryTerm).order_by(GlossaryTerm.source_term)
    if show_id:
        q = q.where((GlossaryTerm.show_id == show_id) | (GlossaryTerm.show_id.is_(None) & GlossaryTerm.movie_id.is_(None)))
    if movie_id:
        q = q.where((GlossaryTerm.movie_id == movie_id) | (GlossaryTerm.show_id.is_(None) & GlossaryTerm.movie_id.is_(None)))
    terms = list((await session.execute(q)).scalars())
    names: dict[str, str] = {}
    for sid in {t.show_id for t in terms if t.show_id}:
        s = await session.get(Show, sid)
        if s:
            names[f"show:{sid}"] = s.title
    for mid in {t.movie_id for t in terms if t.movie_id}:
        m = await session.get(Movie, mid)
        if m:
            names[f"movie:{mid}"] = m.title
    return [view(t, names) for t in terms]


@router.post("")
async def create_term(body: TermIn, session: AsyncSession = Depends(get_db)):
    t = GlossaryTerm()
    await _apply(session, t, body)
    session.add(t)
    await session.commit()
    return view(t)


@router.put("/{term_id}")
async def update_term(term_id: int, body: TermIn, session: AsyncSession = Depends(get_db)):
    t = await session.get(GlossaryTerm, term_id)
    if t is None:
        raise HTTPException(404, "term not found")
    await _apply(session, t, body)
    await session.commit()
    return view(t)


@router.delete("/{term_id}")
async def delete_term(term_id: int, session: AsyncSession = Depends(get_db)):
    t = await session.get(GlossaryTerm, term_id)
    if t is not None:
        await session.delete(t)
        await session.commit()
    return {"ok": True}
