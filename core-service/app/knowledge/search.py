"""Hybrid retrieval: pgvector cosine similarity + Spanish full-text search, fused with Reciprocal Rank
Fusion. Statements that contradict the catalog (open conflicts) are redacted before anything is returned
to the assistant, so an outdated price or duration can never reach a customer."""

import re
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .embeddings import get_embedder, normalize

RRF_K = 60
CANDIDATES = 20

# Tenant + branch scope. Only constant SQL is concatenated here; every value is a bound parameter.
_SCOPE = "c.company_id = :company AND (CAST(:branch AS uuid) IS NULL OR c.branch_id IS NULL OR c.branch_id = :branch)"
_VECTOR_SQL = (
    "SELECT c.id, 1 - (c.embedding <=> CAST(:qvec AS vector)) AS score FROM knowledge_chunks c "  # noqa: S608
    f"WHERE {_SCOPE} ORDER BY c.embedding <=> CAST(:qvec AS vector) LIMIT :n"
)
_FTS_SQL = (
    "SELECT c.id, ts_rank_cd(c.tsv, q) AS score FROM knowledge_chunks c, to_tsquery('spanish', :tsq) q "  # noqa: S608
    f"WHERE {_SCOPE} AND c.tsv @@ q ORDER BY score DESC LIMIT :n"
)


def _or_query(q: str) -> str:
    words = [w for w in normalize(q).split() if len(w) >= 3 and not w.isdigit()][:12]
    return " | ".join(re.sub(r"[^a-z0-9ñ]", "", w) for w in words if re.sub(r"[^a-z0-9ñ]", "", w))


async def search(
    session: AsyncSession,
    company_id: uuid.UUID,
    query: str,
    *,
    top_k: int = 5,
    branch_id: uuid.UUID | None = None,
    include_conflicting: bool = False,
) -> list[dict]:
    qvec = await get_embedder().embed_query(query)
    params = {"company": company_id, "branch": branch_id, "qvec": str(qvec), "n": CANDIDATES, "tsq": _or_query(query)}
    vec_rows = (await session.execute(text(_VECTOR_SQL), params)).all()
    fts_rows = (await session.execute(text(_FTS_SQL), params)).all() if params["tsq"] else []

    fused: dict[uuid.UUID, float] = {}
    for rows in (vec_rows, fts_rows):
        for rank, row in enumerate(rows):
            fused[row.id] = fused.get(row.id, 0.0) + 1.0 / (RRF_K + rank + 1)
    best = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
    if not best:
        return []
    vec_score = {r.id: float(r.score) for r in vec_rows}
    details = {
        r.id: r
        for r in (
            await session.execute(
                text("""
        SELECT c.id, c.content, c.source, c.source_ref, c.metadata, c.has_conflict, c.document_id, d.title
        FROM knowledge_chunks c LEFT JOIN knowledge_documents d ON d.id = c.document_id
        WHERE c.id = ANY(:ids)"""),
                {"ids": [cid for cid, _ in best]},
            )
        ).all()
    }
    redactions = (
        {}
        if include_conflicting
        else await _open_conflict_lines(session, [cid for cid, _ in best if details[cid].has_conflict])
    )
    results = []
    for cid, score in best:
        content = details[cid].content
        if cid in redactions:
            content = redact(content, redactions[cid])
            if not content.strip():
                continue
        results.append(_result(cid, score, details[cid], content, vec_score))
    return results


REDACTED = "[dato de precio/duración omitido por no coincidir con el catálogo vigente; usar list_services]"


def redact(content: str, excerpts: list[str]) -> str:
    """Replace every line containing a conflicting statement."""
    out = []
    for line in content.splitlines():
        stripped = line.strip()
        if stripped and any(stripped.startswith(e[:200]) for e in excerpts):
            out.append(REDACTED)
        else:
            out.append(line)
    kept = [ln for ln in out if ln != REDACTED]
    return "\n".join(out) if kept else ""


async def _open_conflict_lines(session: AsyncSession, chunk_ids: list) -> dict:
    if not chunk_ids:
        return {}
    rows = (
        await session.execute(
            text("""
        SELECT chunk_id, excerpt FROM knowledge_conflicts
        WHERE chunk_id = ANY(:ids) AND status = 'open'"""),
            {"ids": chunk_ids},
        )
    ).all()
    out: dict = {}
    for r in rows:
        out.setdefault(r.chunk_id, []).append(r.excerpt)
    return out


def _result(cid, score, d, content, vec_score) -> dict:
    return {
        "chunk_id": str(cid),
        "content": content,
        "source": d.source,
        "source_ref": d.source_ref,
        "title": d.title or "Catálogo (base de datos)",
        "document_id": str(d.document_id) if d.document_id else None,
        "metadata": d.metadata,
        "has_conflict": d.has_conflict,
        "score": round(score, 5),
        "similarity": round(vec_score.get(cid, 0.0), 4),
    }
