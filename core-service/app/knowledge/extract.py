"""Text + table extraction from uploaded files (PDF, Word, Excel, CSV, plain text)."""

import csv
import io
from dataclasses import dataclass, field
from pathlib import PurePath


class UnsupportedFile(Exception):
    pass


@dataclass
class Block:
    kind: str  # "text" | "table"
    text: str = ""
    header: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    meta: dict = field(default_factory=dict)  # page / sheet / section / table title


SUPPORTED = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".xlsm": "xlsx",
    ".xls": "xls",
    ".csv": "csv",
    ".txt": "text",
    ".md": "text",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".tif": "image",
    ".tiff": "image",
}


@dataclass
class ExtractionInfo:
    pages: int = 0
    ocr_pages: list[int] = field(default_factory=list)
    confidences: list[float] = field(default_factory=list)
    ocr_engine: str | None = None
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        conf = round(sum(self.confidences) / len(self.confidences), 1) if self.confidences else None
        return {
            "pages": self.pages,
            "ocr_pages": self.ocr_pages,
            "ocr_engine": self.ocr_engine,
            "ocr_confidence": conf,
            "warnings": self.warnings,
        }


def _ocr(image, info: ExtractionInfo, page: int | None, engine) -> Block | None:
    from ..config import get_settings

    result = engine.recognize(image)
    info.ocr_engine = engine.name
    if page is not None:
        info.ocr_pages.append(page)
    if result.confidence is not None:
        info.confidences.append(result.confidence)
        if result.confidence < get_settings().ocr_low_confidence:
            where = f"la página {page}" if page else "la imagen"
            info.warnings.append(
                f"OCR de baja confianza en {where} ({result.confidence:.0f}%): revisa el texto extraído."
            )
    if not result.text.strip():
        return None
    return Block(kind="text", text=result.text, meta={**({"page": page} if page else {}), "ocr": True})


def detect_kind(filename: str) -> str:
    ext = PurePath(filename.lower()).suffix
    if ext not in SUPPORTED:
        raise UnsupportedFile(
            f"Formato no soportado: {ext or 'sin extensión'} (usa PDF, DOCX, XLSX, XLS, CSV, TXT o imágenes PNG/JPG)"
        )
    return SUPPORTED[ext]


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def _table(rows: list[list], meta: dict) -> Block | None:
    rows = [[_cell(c) for c in r] for r in rows if r and any(_cell(c) for c in r)]
    if not rows:
        return None
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    header, body = rows[0], rows[1:]
    if not body:  # single-row table: treat as text
        return Block(kind="text", text=" | ".join(c for c in header if c), meta=meta)
    header = [h or f"col{i + 1}" for i, h in enumerate(header)]
    return Block(kind="table", header=header, rows=body, meta=meta)


def _pdf(data: bytes, info: ExtractionInfo, engine_factory) -> list[Block]:
    import pdfplumber

    from ..config import get_settings

    s = get_settings()
    blocks: list[Block] = []
    engine = None
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        info.pages = len(pdf.pages)
        for pno, page in enumerate(pdf.pages, 1):
            tables = page.find_tables()
            page_blocks = [b for b in (_table(t.extract(), {"page": pno}) for t in tables) if b]
            # text outside table areas (avoid indexing table content twice)
            boxes = [t.bbox for t in tables]

            def outside_tables(obj, boxes=boxes) -> bool:
                if obj.get("object_type") != "char":
                    return True
                cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
                return not any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in boxes)

            text = (page.filter(outside_tables) if boxes else page).extract_text() or ""
            if text.strip():
                page_blocks.append(Block(kind="text", text=text, meta={"page": pno}))
            digital_chars = len(text.strip()) + sum(
                len(" ".join(r)) for b in page_blocks if b.kind == "table" for r in b.rows
            )
            if digital_chars < s.ocr_min_page_chars:  # scanned page (image only)
                if len(info.ocr_pages) >= s.ocr_max_pages:
                    info.warnings.append(f"Se aplicó OCR solo a las primeras {s.ocr_max_pages} páginas escaneadas.")
                    continue
                engine = engine or engine_factory()
                if engine is None:
                    raise UnsupportedFile(
                        "El PDF está escaneado (sin texto digital) y el OCR está desactivado " "(OCR_PROVIDER=none)."
                    )
                image = page.to_image(resolution=s.ocr_dpi).original
                ocr_block = _ocr(image, info, pno, engine)
                page_blocks = [ocr_block] if ocr_block else []
            blocks.extend(page_blocks)
    return blocks


def _image(data: bytes, info: ExtractionInfo, engine_factory) -> list[Block]:
    from PIL import Image, ImageSequence, UnidentifiedImageError

    engine = engine_factory()
    if engine is None:
        raise UnsupportedFile("Las imágenes requieren OCR y está desactivado (OCR_PROVIDER=none).")
    try:
        img = Image.open(io.BytesIO(data))
    except UnidentifiedImageError as exc:
        raise UnsupportedFile("La imagen está dañada o no es un formato soportado") from exc
    frames = list(ImageSequence.Iterator(img))[:40]  # multi-page TIFF
    info.pages = len(frames)
    blocks = []
    for n, frame in enumerate(frames, 1):
        b = _ocr(frame.copy(), info, n if len(frames) > 1 else None, engine)
        if b:
            blocks.append(b)
    return blocks


def _docx(data: bytes) -> list[Block]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    blocks: list[Block] = []
    section, buf = None, []

    def flush():
        if buf:
            blocks.append(Block(kind="text", text="\n".join(buf), meta={"section": section} if section else {}))
            buf.clear()

    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, document)
            txt = p.text.strip()
            if not txt:
                continue
            if (p.style is not None and p.style.name or "").lower().startswith(("heading", "título", "title")):
                flush()
                section = txt
                buf.append(txt)
            else:
                buf.append(txt)
        elif tag == "tbl":
            flush()
            t = Table(child, document)
            b = _table([[c.text for c in row.cells] for row in t.rows], {"section": section} if section else {})
            if b:
                blocks.append(b)
    flush()
    return blocks


def _xlsx(data: bytes) -> list[Block]:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    blocks = []
    for ws in wb.worksheets:
        b = _table([list(r) for r in ws.iter_rows(values_only=True)], {"sheet": ws.title})
        if b:
            blocks.append(b)
    wb.close()
    return blocks


def _xls(data: bytes) -> list[Block]:
    import xlrd

    book = xlrd.open_workbook(file_contents=data)
    blocks = []
    for sh in book.sheets():
        b = _table([sh.row_values(i) for i in range(sh.nrows)], {"sheet": sh.name})
        if b:
            blocks.append(b)
    return blocks


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _csv(data: bytes) -> list[Block]:
    text = _decode(data)
    dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t") if text.strip() else csv.excel
    b = _table(list(csv.reader(io.StringIO(text), dialect)), {})
    return [b] if b else []


def extract(filename: str, data: bytes, engine_factory=None) -> tuple[list[Block], ExtractionInfo]:
    """Blocks of text/tables + extraction info. Synchronous and CPU heavy (OCR): call it in a thread."""
    from .ocr import get_ocr

    engine_factory = engine_factory or get_ocr
    kind = detect_kind(filename)
    info = ExtractionInfo()
    if kind == "pdf":
        blocks = _pdf(data, info, engine_factory)
    elif kind == "image":
        blocks = _image(data, info, engine_factory)
    else:
        fn = {
            "docx": _docx,
            "xlsx": _xlsx,
            "xls": _xls,
            "csv": _csv,
            "text": lambda d: [Block(kind="text", text=_decode(d))],
        }[kind]
        blocks = fn(data)
    if not any((b.text.strip() if b.kind == "text" else b.rows) for b in blocks):
        hint = (
            ", ni siquiera con OCR (¿página en blanco o imagen ilegible?)" if info.ocr_pages or kind == "image" else ""
        )
        raise UnsupportedFile(f"No se encontró texto en el archivo{hint}")
    return blocks, info


def extract_blocks(filename: str, data: bytes) -> list[Block]:
    return extract(filename, data)[0]
