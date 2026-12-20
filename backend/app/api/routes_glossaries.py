from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import Glossary, GlossaryTerm
from ..schemas import GlossaryIn, GlossaryOut, GlossaryTermIn, GlossaryTermOut

router = APIRouter(prefix="/api/glossaries", tags=["glossaries"])


async def _get(session: AsyncSession, gid: int) -> Glossary:
    g = await session.get(Glossary, gid)
    if not g:
        raise HTTPException(404, "glossary not found")
    return g


@router.get("", response_model=list[GlossaryOut])
async def list_glossaries(session: AsyncSession = Depends(get_session)):
    return list((await session.execute(select(Glossary).order_by(Glossary.title))).scalars())


@router.post("", response_model=GlossaryOut, status_code=201)
async def create_glossary(body: GlossaryIn, session: AsyncSession = Depends(get_session)):
    g = Glossary(external_id=body.external_id, media_type=body.media_type, title=body.title, tone_notes=body.tone_notes)
    g.terms = [GlossaryTerm(**t.model_dump()) for t in body.terms]
    session.add(g)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "a glossary with this external_id already exists") from None
    await session.refresh(g)
    return g


@router.get("/{gid}", response_model=GlossaryOut)
async def get_glossary(gid: int, session: AsyncSession = Depends(get_session)):
    return await _get(session, gid)


@router.put("/{gid}", response_model=GlossaryOut)
async def replace_glossary(gid: int, body: GlossaryIn, session: AsyncSession = Depends(get_session)):
    g = await _get(session, gid)
    g.external_id, g.media_type, g.title, g.tone_notes = body.external_id, body.media_type, body.title, body.tone_notes
    g.terms.clear()
    await session.flush()
    g.terms.extend(GlossaryTerm(**t.model_dump()) for t in body.terms)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "a glossary with this external_id already exists") from None
    await session.refresh(g)
    return g


@router.delete("/{gid}", status_code=204)
async def delete_glossary(gid: int, session: AsyncSession = Depends(get_session)):
    g = await session.get(Glossary, gid)
    if g:
        await session.delete(g)
        await session.commit()


@router.post("/{gid}/terms", response_model=GlossaryTermOut, status_code=201)
async def add_term(gid: int, body: GlossaryTermIn, session: AsyncSession = Depends(get_session)):
    await _get(session, gid)
    t = GlossaryTerm(glossary_id=gid, **body.model_dump())
    session.add(t)
    await session.commit()
    await session.refresh(t)
    return t


@router.delete("/{gid}/terms/{tid}", status_code=204)
async def delete_term(gid: int, tid: int, session: AsyncSession = Depends(get_session)):
    t = await session.get(GlossaryTerm, tid)
    if t and t.glossary_id == gid:
        await session.delete(t)
        await session.commit()
