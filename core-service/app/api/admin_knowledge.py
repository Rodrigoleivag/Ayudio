"""Admin: knowledge base (document ingestion for RAG, consistency conflicts, search tester)."""

import hashlib
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..jobs.queue import enqueue
from ..knowledge.embeddings import get_embedder
from ..knowledge.extract import UnsupportedFile, detect_kind
from ..knowledge.search import search
from ..models import (
    ChunkSource,
    ConflictStatus,
    DocumentStatus,
    KnowledgeChunk,
    KnowledgeConflict,
    KnowledgeDocument,
)
from .common import get_branch, owned
from .deps import AdminContext, get_admin_context

router = APIRouter(prefix="/admin/knowledge", tags=["admin: knowledge base (RAG)"])


def _doc_out(d: KnowledgeDocument) -> dict:
    return {
        "id": d.id,
        "title": d.title,
        "filename": d.filename,
        "content_type": d.content_type,
        "size_bytes": d.size_bytes,
        "branch_id": d.branch_id,
        "status": d.status.value,
        "error": d.error,
        "chunk_count": d.chunk_count,
        "conflict_count": d.conflict_count,
        "embedding_model": d.embedding_model,
        "extraction_info": d.extraction_info or {},
        "created_at": d.created_at,
        "processed_at": d.processed_at,
    }


def _conflict_out(c: KnowledgeConflict) -> dict:
    return {
        "id": c.id,
        "document_id": c.document_id,
        "service_id": c.service_id,
        "kind": c.kind.value,
        "document_value": c.document_value,
        "catalog_value": c.catalog_value,
        "excerpt": c.excerpt,
        "status": c.status.value,
        "updated_at": c.updated_at,
    }


async def _read_upload(file: UploadFile) -> bytes:
    limit = get_settings().knowledge_max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"Archivo demasiado grande (máximo {get_settings().knowledge_max_upload_mb} MB)")
    if not data:
        raise HTTPException(422, "Archivo vacío")
    try:
        detect_kind(file.filename or "")
    except UnsupportedFile as exc:
        raise HTTPException(415, str(exc)) from exc
    return data


@router.post("/documents", status_code=202)
async def upload_document(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    branch_id: uuid.UUID | None = Form(default=None),
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    ctx.ensure_company_admin()
    if branch_id:
        await get_branch(session, ctx.company, branch_id)
    data = await _read_upload(file)
    doc = KnowledgeDocument(
        company_id=ctx.company.id,
        branch_id=branch_id,
        title=(title or file.filename or "Documento")[:200],
        filename=file.filename or "document",
        content_type=file.content_type or "application/octet-stream",
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        content=data,
        status=DocumentStatus.PENDING,
        uploaded_by=ctx.user.id,
    )
    try:
        async with session.begin_nested():
            session.add(doc)
            await session.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Este archivo ya fue cargado") from exc
    await enqueue(session, "knowledge.ingest", {"document_id": str(doc.id)}, company_id=ctx.company.id)
    return _doc_out(doc)


@router.get("/documents")
async def list_documents(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    rows = (
        (
            await session.execute(
                select(KnowledgeDocument)
                .where(KnowledgeDocument.company_id == ctx.company.id)
                .order_by(KnowledgeDocument.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_doc_out(d) for d in rows]


@router.get("/documents/{document_id}")
async def get_document(
    document_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    doc = await owned(session, KnowledgeDocument, document_id, ctx.company, "Document")
    chunks = (
        (
            await session.execute(
                select(KnowledgeChunk).where(KnowledgeChunk.document_id == doc.id).order_by(KnowledgeChunk.position)
            )
        )
        .scalars()
        .all()
    )
    conflicts = (
        (
            await session.execute(
                select(KnowledgeConflict)
                .where(KnowledgeConflict.document_id == doc.id)
                .order_by(KnowledgeConflict.created_at)
            )
        )
        .scalars()
        .all()
    )
    return {
        **_doc_out(doc),
        "chunks": [
            {
                "id": c.id,
                "position": c.position,
                "content": c.content,
                "metadata": c.chunk_metadata,
                "has_conflict": c.has_conflict,
            }
            for c in chunks
        ],
        "conflicts": [_conflict_out(c) for c in conflicts],
    }


@router.put("/documents/{document_id}/file", status_code=202)
async def replace_file(
    document_id: uuid.UUID,
    file: UploadFile = File(...),
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    """Upload a new version of a document; its chunks are re-indexed and conflicts re-checked."""
    ctx.ensure_company_admin()
    doc = await owned(session, KnowledgeDocument, document_id, ctx.company, "Document")
    data = await _read_upload(file)
    doc.content, doc.filename = data, file.filename or doc.filename
    doc.size_bytes, doc.sha256 = len(data), hashlib.sha256(data).hexdigest()
    doc.content_type = file.content_type or doc.content_type
    doc.status, doc.error = DocumentStatus.PENDING, None
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Ese archivo ya existe en otro documento") from exc
    await enqueue(session, "knowledge.ingest", {"document_id": str(doc.id)}, company_id=ctx.company.id)
    return _doc_out(doc)


@router.post("/documents/{document_id}/reprocess", status_code=202)
async def reprocess(
    document_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_company_admin()
    doc = await owned(session, KnowledgeDocument, document_id, ctx.company, "Document")
    doc.status = DocumentStatus.PENDING
    await enqueue(session, "knowledge.ingest", {"document_id": str(doc.id)}, company_id=ctx.company.id)
    return _doc_out(doc)


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_company_admin()
    await session.delete(await owned(session, KnowledgeDocument, document_id, ctx.company, "Document"))


@router.get("/conflicts")
async def list_conflicts(
    status: ConflictStatus | None = ConflictStatus.OPEN,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(KnowledgeConflict).where(KnowledgeConflict.company_id == ctx.company.id)
    if status:
        stmt = stmt.where(KnowledgeConflict.status == status)
    return [_conflict_out(c) for c in (await session.execute(stmt.order_by(KnowledgeConflict.created_at))).scalars()]


@router.post("/conflicts/{conflict_id}/ignore")
async def ignore_conflict(
    conflict_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    """Accept the document as-is (e.g. it describes a promotion); the chunk becomes searchable again."""
    ctx.ensure_company_admin()
    from ..knowledge.conflicts import recheck_document

    c = await owned(session, KnowledgeConflict, conflict_id, ctx.company, "Conflict")
    c.status = ConflictStatus.IGNORED
    await session.flush()
    await recheck_document(session, await session.get(KnowledgeDocument, c.document_id))
    return _conflict_out(c)


@router.post("/catalog/sync", status_code=202)
async def catalog_sync(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    ctx.ensure_company_admin()
    await enqueue(
        session,
        "knowledge.catalog_sync",
        {"company_id": str(ctx.company.id)},
        company_id=ctx.company.id,
        dedupe_key=f"catalog_sync:{ctx.company.id}",
    )
    return {"status": "queued"}


@router.post("/reindex", status_code=202)
async def reindex(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    ctx.ensure_company_admin()
    await enqueue(
        session,
        "knowledge.reindex_company",
        {"company_id": str(ctx.company.id)},
        company_id=ctx.company.id,
        dedupe_key=f"reindex:{ctx.company.id}",
    )
    return {"status": "queued"}


@router.get("/search")
async def search_tester(
    q: str = Query(min_length=1, max_length=500),
    branch_id: uuid.UUID | None = None,
    top_k: int = Query(default=5, ge=1, le=20),
    include_conflicting: bool = False,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    """What the assistant would retrieve for a question (optionally showing excluded conflicting chunks)."""
    return await search(
        session, ctx.company.id, q, top_k=top_k, branch_id=branch_id, include_conflicting=include_conflicting
    )


@router.get("/status")
async def status(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    counts = dict(
        (
            await session.execute(
                select(KnowledgeChunk.source, func.count())
                .where(KnowledgeChunk.company_id == ctx.company.id)
                .group_by(KnowledgeChunk.source)
            )
        ).all()
    )
    open_conflicts = await session.scalar(
        select(func.count())
        .select_from(KnowledgeConflict)
        .where(KnowledgeConflict.company_id == ctx.company.id, KnowledgeConflict.status == ConflictStatus.OPEN)
    )
    return {
        "embedding_provider": get_settings().embedding_provider,
        "embedding_model": get_embedder().name,
        "catalog_chunks": counts.get(ChunkSource.CATALOG, 0),
        "document_chunks": counts.get(ChunkSource.DOCUMENT, 0),
        "open_conflicts": open_conflicts,
    }
