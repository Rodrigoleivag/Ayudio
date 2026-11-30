"""OCR: scanned PDFs (image-only pages) and photos go through the same pipeline and consistency checks."""

import io
import shutil

import httpx
import pypdfium2
import pytest
import respx
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer
from test_knowledge import setup_catalog, upload

from app.config import get_settings
from app.jobs.worker import run_pending
from app.knowledge import ocr


def _has_spanish_tesseract() -> bool:
    if shutil.which("tesseract") is None:
        return False
    import pytesseract

    return "spa" in pytesseract.get_languages()


needs_tesseract = pytest.mark.skipif(not _has_spanish_tesseract(), reason="tesseract + spa data not installed")

PRICE_LIST = [
    "Lista de precios 2026",
    "Masaje Relajante: 60 minutos. Precio: $32.000.",
    "Color Completo: 90 minutos. Precio: $45.000.",
    "Llegar 10 minutos antes. No se recomienda el masaje durante el embarazo.",
]


def _digital_pdf(pages: list[list[str]]) -> bytes:
    buf = io.BytesIO()
    styles = getSampleStyleSheet()
    story = []
    for i, lines in enumerate(pages):
        if i:
            story.append(PageBreak())
        for line in lines:
            story += [Paragraph(line, styles["BodyText"]), Spacer(1, 8)]
    SimpleDocTemplate(buf, pagesize=A4).build(story)
    return buf.getvalue()


def _rasterize(pdf_bytes: bytes, dpi: int = 200) -> list[Image.Image]:
    doc = pypdfium2.PdfDocument(pdf_bytes)
    return [doc[i].render(scale=dpi / 72).to_pil().convert("RGB") for i in range(len(doc))]


def scanned_pdf(lines: list[str]) -> bytes:
    """A real 'scan': the page is an image, there is no digital text at all."""
    [img] = _rasterize(_digital_pdf([lines]))
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=200)
    return buf.getvalue()


def mixed_pdf() -> bytes:
    """Page 1 digital text, page 2 scanned."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    writer.add_page(
        PdfReader(io.BytesIO(_digital_pdf([["Política de estacionamiento gratuito para clientas."]]))).pages[0]
    )
    writer.add_page(PdfReader(io.BytesIO(scanned_pdf(PRICE_LIST))).pages[0])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def photo_png(lines: list[str]) -> bytes:
    [img] = _rasterize(_digital_pdf([lines]), dpi=150)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@needs_tesseract
async def test_scanned_pdf_is_ocrd_and_checked_against_catalog(client, tenant):
    await setup_catalog(client, tenant)
    data = scanned_pdf(PRICE_LIST)
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        assert not (pdf.pages[0].extract_text() or "").strip()  # truly no digital text
    doc_id = (await upload(client, tenant, "lista-escaneada.pdf", data)).json()["id"]
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["status"] == "ready", doc["error"]
    info = doc["extraction_info"]
    assert info["ocr_pages"] == [1] and info["ocr_engine"] == "tesseract" and info["ocr_confidence"] > 70
    text = " ".join(c["content"] for c in doc["chunks"])
    assert "Masaje Relajante" in text and "embarazo" in text
    assert all(c["metadata"].get("ocr") for c in doc["chunks"])
    # the outdated price read by OCR is detected like any other text
    assert [(c["document_value"], c["catalog_value"]) for c in doc["conflicts"]] == [("$32.000", "$35.000")]
    res = (
        await client.get("/admin/knowledge/search", headers=tenant["headers"], params={"q": "masaje embarazo"})
    ).json()
    assert any("embarazo" in r["content"] for r in res) and not any("$32.000" in r["content"] for r in res)


@needs_tesseract
async def test_only_scanned_pages_are_ocrd(client, tenant):
    await setup_catalog(client, tenant)
    doc_id = (await upload(client, tenant, "mixto.pdf", mixed_pdf())).json()["id"]
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["extraction_info"]["pages"] == 2 and doc["extraction_info"]["ocr_pages"] == [2]
    by_page = {c["metadata"]["page"]: c for c in doc["chunks"]}
    assert "estacionamiento" in by_page[1]["content"] and not by_page[1]["metadata"].get("ocr")


@needs_tesseract
async def test_photo_of_price_list(client, tenant):
    await setup_catalog(client, tenant)
    doc_id = (await upload(client, tenant, "foto-pizarra.png", photo_png(PRICE_LIST[:2]))).json()["id"]
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["status"] == "ready" and "Masaje Relajante" in doc["chunks"][0]["content"]
    assert doc["conflict_count"] == 1


async def test_scanned_pdf_with_ocr_disabled_explains(client, tenant, monkeypatch):
    monkeypatch.setattr(get_settings(), "ocr_provider", "none")
    doc_id = (await upload(client, tenant, "scan.pdf", scanned_pdf(["Hola"]))).json()["id"]
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["status"] == "failed" and "OCR" in doc["error"]


async def test_low_confidence_warning_and_corrupt_image(client, tenant, monkeypatch):
    class Blurry:
        name = "fake"

        def recognize(self, image):
            return ocr.OcrResult("Masaje Relajante precio a consultar", 41.0)

    monkeypatch.setattr(ocr, "get_ocr", lambda: Blurry())
    doc_id = (await upload(client, tenant, "borrosa.jpg", photo_png(["x"]))).json()["id"]
    bad_id = (await upload(client, tenant, "rota.png", b"\x89PNG not really")).json()["id"]
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["status"] == "ready" and "baja confianza" in doc["extraction_info"]["warnings"][0]
    bad = (await client.get(f"/admin/knowledge/documents/{bad_id}", headers=tenant["headers"])).json()
    assert bad["status"] == "failed" and "dañada" in bad["error"]


@respx.mock
def test_nim_vision_ocr_contract(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "nvidia_api_key", "nvapi-x")
    route = respx.post("https://integrate.api.nvidia.com/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": "Masaje Relajante | $35.000"}}]})
    )
    result = ocr.NimVisionOCR().recognize(Image.new("RGB", (800, 600), "white"))
    assert result.text == "Masaje Relajante | $35.000" and result.confidence is None
    import json

    body = json.loads(route.calls[0].request.content)
    content = body["messages"][0]["content"]
    assert body["model"] == "meta/llama-3.2-90b-vision-instruct" and body["temperature"] == 0
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
