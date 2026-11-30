"""Knowledge base (RAG): uploaded documents, chunks with embeddings, and DB-consistency conflicts."""

import enum
import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Timestamps, UUIDPk

# Fixed by migration 0001. Changing it requires a migration + full re-embedding.
EMBEDDING_DIM = 1024


class DocumentStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class KnowledgeDocument(UUIDPk, Timestamps, Base):
    __tablename__ = "knowledge_documents"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # NULL => applies to every branch.
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(
            DocumentStatus,
            name="document_status",
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
            length=20,
        ),
        nullable=False,
        default=DocumentStatus.PENDING,
    )
    error: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    conflict_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding_model: Mapped[str | None] = mapped_column(String(120))
    # {"pages": 3, "ocr_pages": [2, 3], "ocr_confidence": 87.5, "warnings": [...]}
    extraction_info: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (UniqueConstraint("company_id", "sha256", name="uq_knowledge_documents_company_sha"),)


class ChunkSource(str, enum.Enum):
    DOCUMENT = "document"  # extracted from an uploaded file
    CATALOG = "catalog"  # generated from the database (services, prices, branches, hours, FAQs, policies)


class KnowledgeChunk(UUIDPk, Base):
    __tablename__ = "knowledge_chunks"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[ChunkSource] = mapped_column(
        Enum(
            ChunkSource,
            name="chunk_source",
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
            length=20,
        ),
        nullable=False,
    )
    source_ref: Mapped[str] = mapped_column(String(200), nullable=False)  # e.g. "service:<uuid>", "doc:<uuid>#3"
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_metadata: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    tsv: Mapped[str] = mapped_column(TSVECTOR, nullable=False)
    # Chunk contains a statement contradicting the catalog (e.g. an old price); that line is redacted in search.
    has_conflict: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("ix_knowledge_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_knowledge_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class ConflictKind(str, enum.Enum):
    PRICE_MISMATCH = "price_mismatch"
    DURATION_MISMATCH = "duration_mismatch"


class ConflictStatus(str, enum.Enum):
    OPEN = "open"
    IGNORED = "ignored"  # admin accepted the document as-is
    RESOLVED = "resolved"  # disappeared after reprocessing / catalog change


class KnowledgeConflict(UUIDPk, Timestamps, Base):
    """A document statement that contradicts the database (the source of truth)."""

    __tablename__ = "knowledge_conflicts"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("knowledge_chunks.id", ondelete="SET NULL"))
    service_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"))
    kind: Mapped[ConflictKind] = mapped_column(
        Enum(
            ConflictKind,
            name="conflict_kind",
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
            length=30,
        ),
        nullable=False,
    )
    document_value: Mapped[str] = mapped_column(String(60), nullable=False)
    catalog_value: Mapped[str] = mapped_column(String(60), nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    # Stable identity so re-checks update instead of duplicating.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[ConflictStatus] = mapped_column(
        Enum(
            ConflictStatus,
            name="conflict_status",
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
            length=20,
        ),
        nullable=False,
        default=ConflictStatus.OPEN,
    )

    __table_args__ = (UniqueConstraint("document_id", "fingerprint", name="uq_knowledge_conflicts_doc_fp"),)
