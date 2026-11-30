"""Chunk persistence (embedding + Spanish full-text vector computed in SQL)."""

import uuid

from sqlalchemy import func, insert, literal
from sqlalchemy.dialects.postgresql import REGCONFIG

from ..models import ChunkSource, KnowledgeChunk
from .chunking import Chunk


async def insert_chunks(
    session,
    company_id: uuid.UUID,
    document_id: uuid.UUID | None,
    source: ChunkSource,
    items: list[tuple[Chunk, uuid.UUID | None, str]],
    embedder,
) -> list[uuid.UUID]:
    if not items:
        return []
    vectors = await embedder.embed_documents([c.content for c, _, _ in items])
    ids = []
    for pos, ((chunk, branch_id, ref), vec) in enumerate(zip(items, vectors, strict=False)):
        cid = uuid.uuid4()
        ids.append(cid)
        await session.execute(
            insert(KnowledgeChunk).values(
                id=cid,
                company_id=company_id,
                branch_id=branch_id,
                document_id=document_id,
                source=source.value,
                source_ref=ref,
                position=pos,
                content=chunk.content,
                chunk_metadata={**chunk.meta, "embedding_model": embedder.name},
                embedding=vec,
                tsv=func.to_tsvector(literal("spanish").cast(REGCONFIG), func.unaccent(chunk.content)),
                has_conflict=False,
            )
        )
    return ids
