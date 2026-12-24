from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy import func, select

from app.api.deps import DbSession, Deps, PageArgs, allow
from app.core.errors import InvalidInputError, NotFoundError
from app.models import DocumentChunk, KnowledgeDocument
from app.models.enums import DocumentCategory
from app.security.principal import Principal
from app.services.audit import record_audit

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
Reader = Annotated[Principal, Depends(allow("knowledge:read"))]
Writer = Annotated[Principal, Depends(allow("knowledge:write"))]


def document_out(d: KnowledgeDocument, chunks: int) -> dict[str, Any]:
    return {
        "id": d.id,
        "filename": d.filename,
        "title": d.title,
        "category": d.category,
        "source": d.source,
        "version": d.version,
        "page_count": d.page_count,
        "chunks": chunks,
        "created_at": d.created_at,
    }


@router.get("/documents")
async def list_documents(
    _: Reader, s: DbSession, page: PageArgs, category: DocumentCategory | None = None
) -> dict[str, Any]:
    count = (
        select(func.count())
        .where(DocumentChunk.document_id == KnowledgeDocument.id)
        .correlate(KnowledgeDocument)
        .scalar_subquery()
    )
    query = select(KnowledgeDocument, count).where(KnowledgeDocument.is_current)
    if category:
        query = query.where(KnowledgeDocument.category == category)
    total = await s.scalar(select(func.count()).select_from(query.subquery()))
    rows = await s.execute(
        query.order_by(KnowledgeDocument.category, KnowledgeDocument.title)
        .limit(page.limit)
        .offset(page.offset)
    )
    return {
        "items": [document_out(d, n) for d, n in rows],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/documents", status_code=201)
async def upload(
    principal: Writer,
    c: Deps,
    file: Annotated[UploadFile, File()],
    category: Annotated[DocumentCategory, Form()],
    source: Annotated[str, Form(max_length=100)] = "upload",
) -> dict[str, Any]:
    limit = c.settings.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise InvalidInputError(f"Files can be at most {c.settings.max_upload_mb} MB")
    if not file.filename or not data:
        raise InvalidInputError("Choose a file that is not empty")
    document = await c.knowledge.ingest(
        filename=file.filename, data=data, category=category, source=source, uploaded_by=principal.user_id
    )
    async with c.db.session() as s:
        record_audit(
            s,
            actor=principal,
            action="knowledge.upload",
            resource_type="document",
            resource_id=document.id,
            details={"filename": document.filename, "version": document.version, "category": category},
        )
        chunks = await s.scalar(select(func.count()).where(DocumentChunk.document_id == document.id)) or 0
    return document_out(document, chunks)


@router.get("/documents/{document_id}")
async def get_document(document_id: uuid.UUID, _: Reader, s: DbSession) -> dict[str, Any]:
    document = await s.get(KnowledgeDocument, document_id)
    if document is None:
        raise NotFoundError("This document does not exist")
    chunks = (
        await s.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.position)
        )
    ).all()
    return {
        **document_out(document, len(chunks)),
        "content": [
            {
                "chunk_id": x.id,
                "position": x.position,
                "heading": x.heading,
                "page": x.page,
                "text": x.content,
            }
            for x in chunks
        ],
    }


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(document_id: uuid.UUID, principal: Writer, c: Deps) -> None:
    async with c.db.session() as s:
        document = await s.get(KnowledgeDocument, document_id)
        if document is None:
            raise NotFoundError("This document does not exist")
        versions = await s.scalars(
            select(KnowledgeDocument).where(KnowledgeDocument.filename == document.filename)
        )
        record_audit(
            s,
            actor=principal,
            action="knowledge.delete",
            resource_type="document",
            resource_id=document_id,
            details={"filename": document.filename},
        )
        for version in versions:
            await s.delete(version)


@router.get("/search")
async def search(
    _: Reader,
    c: Deps,
    q: Annotated[str, Query(min_length=2, max_length=500)],
    category: Annotated[list[DocumentCategory] | None, Query()] = None,
    source: str | None = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 6,
) -> dict[str, Any]:
    hits = await c.knowledge.search(
        q, categories=[x.value for x in category] if category else None, source=source, limit=limit
    )
    return {
        "query": q,
        "items": [
            {
                "chunk_id": h.chunk_id,
                "document_id": h.document_id,
                "filename": h.filename,
                "title": h.title,
                "category": h.category,
                "version": h.version,
                "heading": h.heading,
                "page": h.page,
                "reference": h.reference,
                "passage": h.content,
                "similarity": h.similarity,
                "matched_by": h.matched_by,
            }
            for h in hits
        ],
    }


@router.get("/index")
async def index_status(_: Reader, c: Deps) -> dict[str, Any]:
    return {**await c.knowledge.index_status(), **c.knowledge_state}


@router.post("/index/rebuild", status_code=202)
async def rebuild(principal: Writer, c: Deps) -> dict[str, str]:
    """Build the generation for the configured model if it is missing, and embed anything that is not embedded yet."""
    async with c.db.session() as s:
        record_audit(s, actor=principal, action="knowledge.rebuild", resource_type="embedding_index")
    c.in_background(c.prepare_knowledge())
    return {"status": "started"}
