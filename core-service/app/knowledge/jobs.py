"""Knowledge job handlers (registered on import by the worker)."""

import uuid

from sqlalchemy import select

from ..jobs.handlers import handler
from ..models import DocumentStatus, KnowledgeDocument
from .ingest import ingest_document, sync_catalog


@handler("knowledge.ingest")
async def _ingest(session, payload: dict, company_id) -> None:
    await ingest_document(session, uuid.UUID(payload["document_id"]))


@handler("knowledge.catalog_sync")
async def _catalog(session, payload: dict, company_id) -> None:
    await sync_catalog(session, uuid.UUID(payload["company_id"]))


@handler("knowledge.reindex_company")
async def _reindex(session, payload: dict, company_id) -> None:
    """Re-embed everything (e.g. after changing EMBEDDING_MODEL)."""
    cid = uuid.UUID(payload["company_id"])
    await sync_catalog(session, cid)
    docs = (
        (
            await session.execute(
                select(KnowledgeDocument.id).where(
                    KnowledgeDocument.company_id == cid, KnowledgeDocument.status != DocumentStatus.PENDING
                )
            )
        )
        .scalars()
        .all()
    )
    for doc_id in docs:
        await ingest_document(session, doc_id)
