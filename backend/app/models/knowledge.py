from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, Computed, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAt, Timestamps, UUIDPrimaryKey, one_of
from app.models.enums import DocumentCategory


class KnowledgeDocument(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "knowledge_documents"
    filename: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(40), index=True)
    source: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(default=1)
    is_current: Mapped[bool] = mapped_column(default=True)
    content_sha256: Mapped[str] = mapped_column(String(64))
    page_count: Mapped[int | None]
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    extra: Mapped[dict[str, Any]] = mapped_column(default=dict)
    chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="document", order_by="DocumentChunk.position", passive_deletes="all"
    )

    __table_args__ = (
        one_of("category", DocumentCategory),
        UniqueConstraint("filename", "version"),
        Index("uq_knowledge_documents_current", "filename", unique=True, postgresql_where=text("is_current")),
    )


class DocumentChunk(UUIDPrimaryKey, Base):
    __tablename__ = "document_chunks"
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"))
    position: Mapped[int]
    heading: Mapped[str | None] = mapped_column(String(300))
    page: Mapped[int | None]
    content: Mapped[str] = mapped_column(Text)
    token_estimate: Mapped[int]
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', coalesce(heading, '') || ' ' || content)", persisted=True)
    )
    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks", lazy="joined")

    __table_args__ = (
        UniqueConstraint("document_id", "position"),
        Index("ix_document_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )


class EmbeddingIndex(UUIDPrimaryKey, CreatedAt, Base):
    """One generation of embeddings. A new model or pipeline version builds a new generation next to the old one."""

    __tablename__ = "embedding_indexes"
    model: Mapped[str] = mapped_column(String(200))
    dimension: Mapped[int]
    pipeline_version: Mapped[int]
    status: Mapped[str] = mapped_column(String(20), default="building")
    activated_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint("status IN ('building', 'active', 'retired')", name="status_valid"),
        UniqueConstraint("model", "pipeline_version"),
        Index(
            "uq_embedding_indexes_one_active",
            "status",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )


class ChunkEmbedding(CreatedAt, Base):
    __tablename__ = "chunk_embeddings"
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="CASCADE"), primary_key=True
    )
    index_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("embedding_indexes.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    # No fixed dimension on the column: each generation has its own, with its own partial HNSW index.
    embedding: Mapped[Any] = mapped_column(Vector())
