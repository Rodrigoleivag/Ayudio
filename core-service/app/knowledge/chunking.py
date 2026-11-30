"""Structure-aware chunking: paragraphs are packed up to a size with overlap; table rows keep their
header ("Columna: valor") so every chunk is self-contained for retrieval."""

import re
from dataclasses import dataclass

from .extract import Block


@dataclass
class Chunk:
    content: str
    meta: dict


def _paragraphs(text: str) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text.replace("\r", ""))
    parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out = []
    for p in parts:  # very long paragraphs are split by sentences
        if len(p) <= 1200:
            out.append(p)
        else:
            out.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+", p) if s.strip())
    return out


def chunk_text(text: str, meta: dict, max_chars: int, overlap: int) -> list[Chunk]:
    chunks, cur = [], ""
    for para in _paragraphs(text):
        if cur and len(cur) + len(para) + 1 > max_chars:
            chunks.append(Chunk(cur, dict(meta)))
            tail = cur[-overlap:] if overlap else ""
            tail = tail[tail.find(" ") + 1 :] if " " in tail else tail
            cur = f"{tail}\n{para}" if tail else para
        else:
            cur = f"{cur}\n{para}" if cur else para
        while len(cur) > max_chars * 1.5:  # pathological single paragraph
            chunks.append(Chunk(cur[:max_chars], dict(meta)))
            cur = cur[max_chars - overlap :]
    if cur.strip():
        chunks.append(Chunk(cur, dict(meta)))
    return chunks


def row_to_text(header: list[str], row: list[str]) -> str:
    return " | ".join(f"{h}: {v}" for h, v in zip(header, row, strict=False) if v)


def chunk_table(block: Block, max_chars: int) -> list[Chunk]:
    title = block.meta.get("sheet") or block.meta.get("section") or "Tabla"
    prefix = f"{title}\n"
    chunks, lines = [], []
    for row in block.rows:
        line = row_to_text(block.header, row)
        if not line:
            continue
        if lines and len(prefix) + sum(len(x) + 1 for x in lines) + len(line) > max_chars:
            chunks.append(Chunk(prefix + "\n".join(lines), {**block.meta, "kind": "table"}))
            lines = []
        lines.append(line)
    if lines:
        chunks.append(Chunk(prefix + "\n".join(lines), {**block.meta, "kind": "table"}))
    return chunks


def chunk_blocks(blocks: list[Block], max_chars: int = 900, overlap: int = 150) -> list[Chunk]:
    out: list[Chunk] = []
    for b in blocks:
        if b.kind == "table":
            out.extend(chunk_table(b, max_chars))
        else:
            out.extend(chunk_text(b.text, {**b.meta, "kind": "text"}, max_chars, overlap))
    return out
