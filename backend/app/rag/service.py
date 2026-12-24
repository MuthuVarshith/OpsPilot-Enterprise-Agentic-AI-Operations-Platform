from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, TextClause, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, InvalidInputError, NotFoundError
from app.database.session import Database
from app.models import ChunkEmbedding, DocumentChunk, EmbeddingIndex, KnowledgeDocument
from app.models.base import utcnow
from app.observability.logging import get_logger
from app.observability.tracing import span
from app.rag.chunking import PIPELINE_VERSION, Chunk, chunk
from app.rag.embeddings import HASHING_MODEL, Embedder, EmbedderRegistry
from app.rag.extract import clean, extract, pdf_title

log = get_logger(__name__)
_BATCH = 64
_RRF_K = 60
_REINDEX_LOCK = 7_301_944


@dataclass(slots=True)
class SearchHit:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    title: str
    category: str
    source: str
    version: int
    heading: str | None
    page: int | None
    content: str
    similarity: float | None
    score: float
    matched_by: list[str]

    @property
    def reference(self) -> str:
        where = f", page {self.page}" if self.page else f", {self.heading}" if self.heading else ""
        return f"{self.filename} v{self.version}{where}"


class KnowledgeService:
    def __init__(self, db: Database, embedders: EmbedderRegistry, min_similarity: float) -> None:
        self._db, self._embedders, self._min_similarity = db, embedders, min_similarity

    # -- embedding generations ---------------------------------------------------------------------------------

    async def _active(self, s: AsyncSession) -> EmbeddingIndex | None:
        return await s.scalar(select(EmbeddingIndex).where(EmbeddingIndex.status == "active"))

    async def ensure_index(self) -> EmbeddingIndex:
        """Make the configured model and pipeline the active generation, building it first if it does not exist.

        The old generation keeps answering searches until the new one is complete, then one transaction swaps them.
        """
        embedder = self._embedders.current
        async with self._db.engine.connect() as guard:
            await guard.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _REINDEX_LOCK})
            try:
                async with self._db.session() as s:
                    active = await self._active(s)
                    if (
                        active
                        and active.model == embedder.model
                        and active.pipeline_version == PIPELINE_VERSION
                    ):
                        return active
                    index = await s.scalar(
                        select(EmbeddingIndex).where(
                            EmbeddingIndex.model == embedder.model,
                            EmbeddingIndex.pipeline_version == PIPELINE_VERSION,
                        )
                    )
                    if index is None:
                        index = EmbeddingIndex(
                            model=embedder.model,
                            dimension=embedder.dimension,
                            pipeline_version=PIPELINE_VERSION,
                        )
                        s.add(index)
                    index.status = "building"
                log.info("embedding_index_building", model=embedder.model)
                await self._embed_missing(index, embedder)
                async with self._db.session() as s:
                    name = f"hnsw_{index.id.hex[:16]}"
                    await s.execute(
                        text(
                            f"CREATE INDEX IF NOT EXISTS {name} ON chunk_embeddings USING hnsw "
                            f"((embedding::vector({int(index.dimension)})) vector_cosine_ops) WHERE index_id = '{index.id}'"
                        )
                    )
                    await s.execute(
                        update(EmbeddingIndex)
                        .where(EmbeddingIndex.status == "active")
                        .values(status="retired")
                    )
                    await s.execute(
                        update(EmbeddingIndex)
                        .where(EmbeddingIndex.id == index.id)
                        .values(status="active", activated_at=utcnow())
                    )
                index.status = "active"
                await self._embed_missing(index, embedder)  # documents added while the swap happened
                log.info("embedding_index_active", model=embedder.model)
                return index
            finally:
                await guard.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _REINDEX_LOCK})

    async def _embed_missing(self, index: EmbeddingIndex, embedder: Embedder) -> None:
        while True:
            async with self._db.session() as s:
                have = select(ChunkEmbedding.chunk_id).where(ChunkEmbedding.index_id == index.id)
                rows = (
                    await s.scalars(select(DocumentChunk).where(DocumentChunk.id.not_in(have)).limit(_BATCH))
                ).all()
                if not rows:
                    return
                texts = [f"{c.heading}\n{c.content}" if c.heading else c.content for c in rows]
                vectors = await embedder.documents(texts)
                s.add_all(
                    ChunkEmbedding(chunk_id=c.id, index_id=index.id, embedding=v)
                    for c, v in zip(rows, vectors, strict=True)
                )

    # -- ingestion ---------------------------------------------------------------------------------------------

    async def ingest(
        self,
        *,
        filename: str,
        data: bytes,
        category: str,
        source: str,
        uploaded_by: uuid.UUID | None = None,
        extra: dict[str, Any] | None = None,
    ) -> KnowledgeDocument:
        filename = re.sub(r"[^\w.\- ]", "_", filename.replace("\\", "/").rsplit("/", 1)[-1]).strip()[:255]
        digest = hashlib.sha256(data).hexdigest()
        with span("rag.ingest", filename=filename):
            async with self._db.session() as s:
                current = await self._current(s, filename)
                if current and current.content_sha256 == digest:
                    raise ConflictError(
                        f"{filename} is already indexed with the same content", code="duplicate_document"
                    )
            pages = clean(extract(filename, data))
            chunks = chunk(pages)
            if not chunks:
                raise InvalidInputError("No text was found in this file")
            index = await self.ensure_index()
            embedder = self._embedders.get(index.model, index.dimension)
            vectors = await embedder.documents([c.embedding_text for c in chunks])
            async with self._db.session() as s:
                # Serialise uploads of the same name, so versions are never assigned twice.
                await s.execute(select(func.pg_advisory_xact_lock(func.hashtext(filename))))
                version = (
                    await s.scalar(
                        select(func.max(KnowledgeDocument.version)).where(
                            KnowledgeDocument.filename == filename
                        )
                    )
                    or 0
                )
                await s.execute(
                    update(KnowledgeDocument)
                    .where(KnowledgeDocument.filename == filename, KnowledgeDocument.is_current)
                    .values(is_current=False)
                )
                document = KnowledgeDocument(
                    filename=filename,
                    title=self._title(filename, data, chunks),
                    category=category,
                    source=source,
                    version=version + 1,
                    content_sha256=digest,
                    uploaded_by_id=uploaded_by,
                    extra=extra or {},
                    page_count=len(pages) if pages[0].number else None,
                )
                s.add(document)
                await s.flush()
                rows = [
                    DocumentChunk(
                        document_id=document.id,
                        position=c.position,
                        heading=c.heading,
                        page=c.page,
                        content=c.content,
                        token_estimate=c.tokens,
                    )
                    for c in chunks
                ]
                s.add_all(rows)
                await s.flush()
                s.add_all(
                    ChunkEmbedding(chunk_id=r.id, index_id=index.id, embedding=v)
                    for r, v in zip(rows, vectors, strict=True)
                )
        log.info("document_indexed", filename=filename, chunks=len(chunks), version=document.version)
        return document

    @staticmethod
    async def _current(s: AsyncSession, filename: str) -> KnowledgeDocument | None:
        return await s.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.filename == filename, KnowledgeDocument.is_current
            )
        )

    @staticmethod
    def _title(filename: str, data: bytes, chunks: list[Chunk]) -> str:
        if filename.lower().endswith(".pdf"):
            title = pdf_title(data)
            return (title or filename.rsplit(".", 1)[0].replace("-", " ").capitalize())[:300]
        return (chunks[0].heading or "").split(" > ")[0][:300] or filename.rsplit(".", 1)[0].replace(
            "-", " "
        ).capitalize()

    # -- retrieval ---------------------------------------------------------------------------------------------

    async def search(
        self, query: str, *, categories: list[str] | None = None, source: str | None = None, limit: int = 5
    ) -> list[SearchHit]:
        """Vector and full-text search, merged by reciprocal rank. Only current document versions are searched."""
        query = query.strip()
        if not query:
            raise InvalidInputError("Enter something to search for")
        with span("rag.search", limit=limit):
            async with self._db.session() as s:
                index = await self._active(s)
            vector: list[float] | None = None
            if index:
                vector = await self._embedders.get(index.model, index.dimension).query(query)
            async with self._db.session() as s:
                await s.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
                filters: list[ColumnElement[bool]] = [KnowledgeDocument.is_current.is_(True)]
                if categories:
                    filters.append(KnowledgeDocument.category.in_(categories))
                if source:
                    filters.append(KnowledgeDocument.source == source)
                pool = max(limit * 4, 20)
                by_vector: dict[uuid.UUID, float] = {}
                if index and vector is not None:
                    rows = await s.execute(
                        self._vector_sql(index.dimension, categories, source),
                        {
                            "v": str(vector),
                            "index_id": index.id,
                            "categories": categories,
                            "source": source,
                            "pool": pool,
                        },
                    )
                    floor = 0.12 if index.model == HASHING_MODEL else self._min_similarity
                    by_vector = {r.id: 1 - r.distance for r in rows if 1 - r.distance >= floor}
                words = " OR ".join(re.findall(r"\w{3,}", query)[:24])
                by_text: list[uuid.UUID] = []
                if words:
                    ts = func.websearch_to_tsquery("english", words)
                    rank = func.ts_rank_cd(DocumentChunk.search_vector, ts, 1)
                    by_text = list(
                        await s.scalars(
                            select(DocumentChunk.id)
                            .join(KnowledgeDocument)
                            .where(DocumentChunk.search_vector.op("@@")(ts), *filters)
                            .order_by(rank.desc())
                            .limit(pool)
                        )
                    )
                scores: dict[uuid.UUID, float] = {}
                for ranking in (list(by_vector), by_text):
                    for position, chunk_id in enumerate(ranking):
                        scores[chunk_id] = scores.get(chunk_id, 0) + 1 / (_RRF_K + position + 1)
                # Sharing a few words is weak evidence on its own, so vectors decide what is relevant when there are any.
                if by_vector:
                    scores = {c: v for c, v in scores.items() if c in by_vector}
                best = sorted(scores, key=lambda c: scores[c], reverse=True)[:limit]
                chunks = {
                    c.id: c for c in await s.scalars(select(DocumentChunk).where(DocumentChunk.id.in_(best)))
                }
                text_hits = set(by_text)
                meaning = "shared words" if index and index.model == HASHING_MODEL else "meaning"
                return [
                    self._hit(chunks[c], by_vector.get(c), scores[c], c in text_hits, meaning) for c in best
                ]

    @staticmethod
    def _vector_sql(dimension: int, categories: list[str] | None, source: str | None) -> TextClause:
        # The cast matches the expression of the generation's partial HNSW index. Only trusted integers are formatted in.
        cast = f"vector({int(dimension)})"
        optional = " AND d.category = ANY(:categories)" if categories else ""
        optional += " AND d.source = :source" if source else ""
        return text(f"""
            SELECT c.id, (e.embedding::{cast}) <=> CAST(:v AS {cast}) AS distance
            FROM chunk_embeddings e
            JOIN document_chunks c ON c.id = e.chunk_id
            JOIN knowledge_documents d ON d.id = c.document_id
            WHERE e.index_id = :index_id AND d.is_current{optional}
            ORDER BY distance LIMIT :pool
        """)  # noqa: S608

    @staticmethod
    def _hit(
        c: DocumentChunk, similarity: float | None, score: float, by_text: bool, meaning: str
    ) -> SearchHit:
        d = c.document
        matched = ([] if similarity is None else [meaning]) + (["keywords"] if by_text else [])
        return SearchHit(
            chunk_id=c.id,
            document_id=d.id,
            filename=d.filename,
            title=d.title,
            category=d.category,
            source=d.source,
            version=d.version,
            heading=c.heading,
            page=c.page,
            content=c.content,
            similarity=None if similarity is None else round(similarity, 3),
            score=round(score, 5),
            matched_by=matched,
        )

    async def get_chunk(self, chunk_id: uuid.UUID) -> tuple[DocumentChunk, list[DocumentChunk]]:
        """A chunk with the ones directly before and after it."""
        async with self._db.session() as s:
            found = await s.get(DocumentChunk, chunk_id)
            if found is None:
                raise NotFoundError("No document chunk has this id")
            near = await s.scalars(
                select(DocumentChunk)
                .where(
                    DocumentChunk.document_id == found.document_id,
                    DocumentChunk.position.between(found.position - 1, found.position + 1),
                )
                .order_by(DocumentChunk.position)
            )
            return found, list(near)

    async def index_status(self) -> dict[str, Any]:
        async with self._db.session() as s:
            rows = (await s.scalars(select(EmbeddingIndex).order_by(EmbeddingIndex.created_at.desc()))).all()
            total = await s.scalar(select(func.count()).select_from(DocumentChunk)) or 0
            counts = dict(
                (
                    await s.execute(
                        select(ChunkEmbedding.index_id, func.count()).group_by(ChunkEmbedding.index_id)
                    )
                )
                .tuples()
                .all()
            )
        current = self._embedders.current
        return {
            "configured_model": current.model,
            "dimension": current.dimension,
            "pipeline_version": PIPELINE_VERSION,
            "semantic": current.model != HASHING_MODEL,
            "chunks": total,
            "generations": [
                {
                    "id": str(r.id),
                    "model": r.model,
                    "dimension": r.dimension,
                    "pipeline_version": r.pipeline_version,
                    "status": r.status,
                    "embedded_chunks": counts.get(r.id, 0),
                    "activated_at": r.activated_at.isoformat() if r.activated_at else None,
                }
                for r in rows
            ],
        }
