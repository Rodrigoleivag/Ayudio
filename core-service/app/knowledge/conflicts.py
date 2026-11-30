"""Consistency check between uploaded documents and the database (the source of truth).

For every chunk, find mentions of catalog services; in the text that follows a mention (up to the next
mention or end of the statement) look for a price and a duration. A price that is not the service's price
(or a per-professional override) — or a different duration — is a conflict. While a conflict is open, the
contradicting line is redacted from everything the assistant retrieves (the rest of the chunk is still
served) until an admin fixes the document, updates the catalog, or accepts the conflict."""

import hashlib
import re
import unicodedata
import uuid
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ConflictKind, ConflictStatus, KnowledgeChunk, KnowledgeConflict, KnowledgeDocument
from ..services.timeutil import format_price
from .catalog import catalog_facts
from .embeddings import normalize

_MONEY = re.compile(
    r"(?:\$\s*(\d{1,3}(?:[.,]\d{3})+|\d{3,7})"  # $35.000 / $35000
    r"|(?:precio|valor|costo|tarifa|price)[^:\d\n]{0,15}[:=]?\s*\$?\s*(\d{1,3}(?:[.,]\d{3})+|\d{3,7})"  # Precio: 35000
    r"|(\d{1,3}(?:[.,]\d{3})+|\d{4,7})\s*(?:clp|pesos))",  # 35.000 CLP
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.!?;](?=\s|$)")  # "$35.000" is not a sentence end (no space after the dot)
_DURATION = re.compile(r"(\d{1,3})\s*(?:min(?:utos|\.)?\b|')", re.IGNORECASE)


@dataclass
class Finding:
    service_id: uuid.UUID
    kind: ConflictKind
    document_value: str
    catalog_value: str
    excerpt: str


_FACT_LABEL = re.compile(r"\s*(precio|valor|costo|tarifa|duraci[oó]n|dura)\b", re.IGNORECASE)


def _same_statement(window: str) -> str:
    """Facts about a service are stated in the same sentence (or table row), or in directly following
    sentences that start with a fact label ("... masaje. Precio: $35.000. Duración: 60 min.")."""
    out, rest = "", window
    for _ in range(3):
        stop = _SENTENCE_END.search(rest)
        if stop is None:
            return out + rest
        out += rest[: stop.end()]
        rest = rest[stop.end() :]
        if not _FACT_LABEL.match(rest):
            return out
    return out


def _amount(raw: str) -> int:
    return int(re.sub(r"[.,]", "", raw))


def _fold_char(ch: str) -> str:
    d = "".join(c for c in unicodedata.normalize("NFKD", ch.lower()) if not unicodedata.combining(c))
    return d[0] if d and d[0].isalnum() else " "


def fold(line: str) -> str:
    """Lower-case, accent-free, punctuation->space, with EXACTLY the same length as `line`
    so that match positions can be used to slice the original text."""
    return "".join(_fold_char(ch) for ch in line)


def _name_variants(name: str) -> list[str]:
    words = fold(name).split()
    variants = {" ".join(words)}
    stripped = " ".join(w for w in re.sub(r"\b\d+\s*min\b", " ", " ".join(words)).split())
    if len(stripped) >= 4:  # "masaje relajante 60 min" is also mentioned as "masaje relajante"
        variants.add(stripped)
    return sorted(variants, key=len, reverse=True)


def find_conflicts(text: str, facts: list[dict]) -> list[Finding]:
    findings: list[Finding] = []
    for line in text.splitlines():
        norm_line = fold(line)
        # locate service mentions in the normalised line (longest names first, no overlaps)
        mentions: list[tuple[int, int, dict]] = []
        for fact in sorted(facts, key=lambda f: len(f["name"]), reverse=True):
            for variant in _name_variants(fact["name"]):
                pattern = r"\s+".join(re.escape(w) for w in variant.split())
                for m in re.finditer(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])", norm_line):
                    if not any(m.start() < e and m.end() > s for s, e, _ in mentions):
                        mentions.append((m.start(), m.end(), fact))
        if not mentions:
            continue
        mentions.sort(key=lambda x: x[0])
        for i, (_start, end, fact) in enumerate(mentions):
            window_end = mentions[i + 1][0] if i + 1 < len(mentions) else len(norm_line)
            window = line[end:window_end]  # fold() preserves length: positions map 1:1
            window = _same_statement(window)
            excerpt = line.strip()[:300]
            money = _MONEY.search(window)
            if money:
                value = _amount(next(g for g in money.groups() if g))
                if value not in fact["allowed_prices"]:
                    allowed = " / ".join(format_price(p, "CLP") for p in sorted(fact["allowed_prices"]))
                    findings.append(
                        Finding(fact["id"], ConflictKind.PRICE_MISMATCH, format_price(value, "CLP"), allowed, excerpt)
                    )
            dur = _DURATION.search(window)
            if dur and int(dur.group(1)) != fact["duration"] and int(dur.group(1)) >= 10:
                findings.append(
                    Finding(
                        fact["id"],
                        ConflictKind.DURATION_MISMATCH,
                        f"{dur.group(1)} min",
                        f"{fact['duration']} min",
                        excerpt,
                    )
                )
    return findings


def _fingerprint(document_id: uuid.UUID, f: Finding) -> str:
    key = f"{document_id}|{f.service_id}|{f.kind.value}|{f.document_value}|{normalize(f.excerpt)}"
    return hashlib.sha256(key.encode()).hexdigest()


async def recheck_document(session: AsyncSession, document: KnowledgeDocument, facts: list[dict] | None = None) -> int:
    """Recompute conflicts for a document; returns the number of open conflicts."""
    facts = facts if facts is not None else await catalog_facts(session, document.company_id)
    chunks = (
        (await session.execute(select(KnowledgeChunk).where(KnowledgeChunk.document_id == document.id))).scalars().all()
    )
    existing = {
        c.fingerprint: c
        for c in (
            await session.execute(select(KnowledgeConflict).where(KnowledgeConflict.document_id == document.id))
        ).scalars()
    }
    seen: set[str] = set()
    flagged: set[uuid.UUID] = set()
    for chunk in chunks:
        for f in find_conflicts(chunk.content, facts):
            fp = _fingerprint(document.id, f)
            seen.add(fp)
            c = existing.get(fp)
            if c is None:
                c = KnowledgeConflict(
                    company_id=document.company_id,
                    document_id=document.id,
                    chunk_id=chunk.id,
                    service_id=f.service_id,
                    kind=f.kind,
                    document_value=f.document_value,
                    catalog_value=f.catalog_value,
                    excerpt=f.excerpt,
                    fingerprint=fp,
                    status=ConflictStatus.OPEN,
                )
                session.add(c)
                existing[fp] = c
            else:
                c.chunk_id = chunk.id
                c.catalog_value = f.catalog_value
                if c.status == ConflictStatus.RESOLVED:
                    c.status = ConflictStatus.OPEN
            if c.status == ConflictStatus.OPEN:
                flagged.add(chunk.id)
    for fp, c in existing.items():
        if fp not in seen and c.status != ConflictStatus.RESOLVED:
            c.status = ConflictStatus.RESOLVED  # fixed in the document or in the catalog
    await session.flush()
    if chunks:
        await session.execute(
            update(KnowledgeChunk)
            .where(KnowledgeChunk.document_id == document.id)
            .values(has_conflict=KnowledgeChunk.id.in_(flagged) if flagged else False)
        )
    document.conflict_count = sum(1 for c in existing.values() if c.status == ConflictStatus.OPEN)
    return document.conflict_count
