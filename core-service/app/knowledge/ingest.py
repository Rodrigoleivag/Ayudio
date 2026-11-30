"""Document ingestion pipeline: extract (+OCR) -> chunk -> embed -> index -> consistency check."""

import asyncio
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..logging import get_logger
from ..models import ChunkSource, Company, DocumentStatus, KnowledgeChunk, KnowledgeDocument
from ..services.timeutil import utcnow
from .catalog import catalog_facts, replace_catalog_chunks
from .chunking import chunk_blocks
from .conflicts import recheck_document
from .embeddings import get_embedder
from .extract import extract
from .store import insert_chunks

log = get_logger(__name__)


async def ingest_document(session: AsyncSession, document_id: uuid.UUID) -> None:
    doc = (
        await session.execute(select(KnowledgeDocument).where(KnowledgeDocument.id == document_id).with_for_update())
    ).scalar_one_or_none()
    if doc is None:
        return
    s = get_settings()
    embedder = get_embedder()
    try:
        data = (
            await session.execute(select(KnowledgeDocument.content).where(KnowledgeDocument.id == doc.id))
        ).scalar_one()
        blocks, info = await asyncio.to_thread(extract, doc.filename, data)
        doc.extraction_info = info.as_dict()
        chunks = chunk_blocks(blocks, s.knowledge_chunk_chars, s.knowledge_chunk_overlap)
        await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == doc.id))
        items = [(c, doc.branch_id, f"doc:{doc.id}#{i}") for i, c in enumerate(chunks)]
        for c, _, _ in items:
            c.meta["document_title"] = doc.title
        await insert_chunks(session, doc.company_id, doc.id, ChunkSource.DOCUMENT, items, embedder)
        await recheck_document(session, doc)
        doc.status, doc.error, doc.chunk_count = DocumentStatus.READY, None, len(items)
        doc.embedding_model, doc.processed_at = embedder.name, utcnow()
        log.info("document_indexed", document=str(doc.id), chunks=len(items), conflicts=doc.conflict_count)
    except Exception as exc:  # noqa: BLE001 - surface the reason to the admin
        log.warning("document_ingest_failed", document=str(doc.id), error=str(exc))
        await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == doc.id))
        doc.status, doc.error, doc.chunk_count = DocumentStatus.FAILED, str(exc)[:1000], 0
        doc.extraction_info = {}


async def sync_catalog(session: AsyncSession, company_id: uuid.UUID) -> dict:
    """Rebuild catalog chunks and re-validate every indexed document against the (possibly new) catalog."""
    company = await session.get(Company, company_id)
    if company is None:
        return {"catalog_chunks": 0, "documents_checked": 0}
    n = await replace_catalog_chunks(session, company, get_embedder())
    facts = await catalog_facts(session, company_id)
    docs = (
        (
            await session.execute(
                select(KnowledgeDocument).where(
                    KnowledgeDocument.company_id == company_id, KnowledgeDocument.status == DocumentStatus.READY
                )
            )
        )
        .scalars()
        .all()
    )
    for d in docs:
        await recheck_document(session, d, facts)
    log.info("catalog_synced", company=str(company_id), chunks=n, documents=len(docs))
    return {"catalog_chunks": n, "documents_checked": len(docs)}
