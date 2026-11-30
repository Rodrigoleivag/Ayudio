"""Knowledge base: ingestion of real PDF/DOCX/XLSX/CSV files, DB consistency checks, hybrid search."""

import io

import docx
import httpx
import openpyxl
import pytest
import respx
from conftest import INTERNAL, add_service_and_pro, onboard_company
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from app.jobs.worker import run_pending


# ------------------------------------------------------------------ file factories
def make_docx(price_relajante="$35.000") -> bytes:
    d = docx.Document()
    d.add_heading("Guía de servicios", level=1)
    d.add_paragraph(
        "Nuestro Masaje Relajante utiliza aceites esenciales de lavanda y aromaterapia. "
        "Recomendamos llegar 10 minutos antes y evitar comidas pesadas."
    )
    d.add_heading("Cuidados posteriores", level=1)
    d.add_paragraph("Después de un teñido no laves tu cabello durante 48 horas y usa champú sin sulfatos.")
    t = d.add_table(rows=1, cols=3)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text, t.rows[0].cells[2].text = "Servicio", "Precio", "Duración"
    for name, price, dur in [("Masaje Relajante", price_relajante, "60 min"), ("Color Completo", "$45.000", "90 min")]:
        row = t.add_row().cells
        row[0].text, row[1].text, row[2].text = name, price, dur
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Lista de precios"
    ws.append(["Servicio", "Precio", "Duración"])
    ws.append(["Masaje Relajante", 35000, "60 min"])
    ws.append(["Color Completo", 45000, "90 min"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def make_pdf() -> bytes:
    buf = io.BytesIO()
    styles = getSampleStyleSheet()
    table = Table([["Servicio", "Precio"], ["Masaje Relajante", "$39.990"]])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, colors.black)]))
    SimpleDocTemplate(buf, pagesize=A4).build(
        [
            Paragraph(
                "Política de estacionamiento: contamos con estacionamiento gratuito para clientas.", styles["Normal"]
            ),
            table,
        ]
    )
    return buf.getvalue()


async def setup_catalog(client, tenant):
    h = tenant["headers"]
    relax, _ = await add_service_and_pro(client, tenant, name="Masaje Relajante", price=35000, minutes=60)
    r = await client.post(
        "/admin/services",
        headers=h,
        json={"name": "Color Completo", "category": "Color", "duration_minutes": 90, "price": 45000},
    )
    color = r.json()
    pros = (await client.get("/admin/professionals", headers=h)).json()
    await client.put(
        f"/admin/professionals/{pros[0]['id']}/services",
        headers=h,
        json=[{"service_id": relax["id"]}, {"service_id": color["id"]}],
    )
    await run_pending()
    return relax, color


async def upload(client, tenant, filename, data, title=None):
    files = {"file": (filename, data, "application/octet-stream")}
    r = await client.post(
        "/admin/knowledge/documents", headers=tenant["headers"], files=files, data={"title": title or filename}
    )
    return r


# ------------------------------------------------------------------ tests
async def test_docx_ingestion_detects_price_conflict_and_excludes_chunk(client, tenant):
    relax, _ = await setup_catalog(client, tenant)
    r = await upload(client, tenant, "guia.docx", make_docx(price_relajante="$32.000"), "Guía de servicios")
    assert r.status_code == 202 and r.json()["status"] == "pending"
    doc_id = r.json()["id"]
    await run_pending()

    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["status"] == "ready" and doc["chunk_count"] >= 2
    assert [(c["kind"], c["document_value"], c["catalog_value"]) for c in doc["conflicts"]] == [
        ("price_mismatch", "$32.000", "$35.000")
    ]
    flagged = [c for c in doc["chunks"] if c["has_conflict"]]
    assert len(flagged) == 1 and "Precio: $32.000" in flagged[0]["content"]
    assert any("Servicio: Masaje Relajante | Precio: $32.000 | Duración: 60 min" in c["content"] for c in doc["chunks"])

    # the assistant's search never returns the contradicting statement, but does return the catalog price
    cid = tenant["company"]["id"]
    res = (
        await client.post(
            f"/internal/companies/{cid}/knowledge/search",
            headers=INTERNAL,
            json={"query": "precio del masaje relajante"},
        )
    ).json()["results"]
    contents = " ".join(x["content"] for x in res)
    assert "$32.000" not in contents and "$35.000" in contents
    redacted = [x for x in res if x["has_conflict"]]
    assert all("omitido" in x["content"] for x in redacted)
    # the admin search tester can still show the raw chunk
    raw = (
        await client.get(
            "/admin/knowledge/search",
            headers=tenant["headers"],
            params={"q": "precio masaje relajante", "include_conflicting": True},
        )
    ).json()
    assert any("$32.000" in x["content"] for x in raw)
    assert res[0]["source"] == "catalog"

    # descriptive knowledge from the same document is still searchable
    res = (
        await client.post(
            f"/internal/companies/{cid}/knowledge/search",
            headers=INTERNAL,
            json={"query": "cuidados después del teñido"},
        )
    ).json()["results"]
    assert "48 horas" in res[0]["content"] and res[0]["title"] == "Guía de servicios"


async def test_fixing_the_catalog_resolves_the_conflict(client, tenant):
    relax, _ = await setup_catalog(client, tenant)
    doc_id = (await upload(client, tenant, "guia.docx", make_docx(price_relajante="$32.000"))).json()["id"]
    await run_pending()
    # the owner decides the document is right: update the price in the admin (source of truth)
    await client.patch(f"/admin/services/{relax['id']}", headers=tenant["headers"], json={"price": 32000})
    await run_pending()  # catalog_sync job: re-embeds catalog + re-checks documents
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["conflict_count"] == 0 and not any(c["has_conflict"] for c in doc["chunks"])
    assert [c["status"] for c in doc["conflicts"]] == ["resolved"]
    res = (
        await client.get("/admin/knowledge/search", headers=tenant["headers"], params={"q": "precio masaje relajante"})
    ).json()
    catalog = next(x for x in res if x["source"] == "catalog" and "Masaje Relajante" in x["content"])
    assert "$32.000" in catalog["content"]


async def test_ignoring_a_conflict_makes_chunk_searchable(client, tenant):
    await setup_catalog(client, tenant)
    doc_id = (await upload(client, tenant, "promo.docx", make_docx(price_relajante="$29.990"))).json()["id"]
    await run_pending()
    conflict = (await client.get("/admin/knowledge/conflicts", headers=tenant["headers"])).json()[0]
    r = await client.post(f"/admin/knowledge/conflicts/{conflict['id']}/ignore", headers=tenant["headers"])
    assert r.json()["status"] == "ignored"
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["conflict_count"] == 0 and not any(c["has_conflict"] for c in doc["chunks"])
    # re-processing keeps the decision
    await client.post(f"/admin/knowledge/documents/{doc_id}/reprocess", headers=tenant["headers"])
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["conflict_count"] == 0 and doc["conflicts"][0]["status"] == "ignored"


async def test_xlsx_and_csv_tables_are_indexed_with_headers(client, tenant):
    await setup_catalog(client, tenant)
    r = await upload(client, tenant, "precios.xlsx", make_xlsx())
    csv_data = b"Servicio;Precio\nColor Completo;45000\n"
    r2 = await upload(client, tenant, "precios.csv", csv_data)
    await run_pending()
    for doc_id in (r.json()["id"], r2.json()["id"]):
        doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
        assert doc["status"] == "ready" and doc["conflict_count"] == 0, doc
    x = (await client.get(f"/admin/knowledge/documents/{r.json()['id']}", headers=tenant["headers"])).json()
    assert x["chunks"][0]["content"].startswith("Lista de precios\nServicio: Masaje Relajante | Precio: 35000")
    assert x["chunks"][0]["metadata"]["sheet"] == "Lista de precios"


async def test_pdf_text_and_table_extraction(client, tenant):
    await setup_catalog(client, tenant)
    doc_id = (await upload(client, tenant, "info.pdf", make_pdf())).json()["id"]
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["status"] == "ready"
    kinds = {c["metadata"]["kind"] for c in doc["chunks"]}
    assert kinds == {"text", "table"}
    assert any("estacionamiento gratuito" in c["content"] for c in doc["chunks"])
    assert [c["document_value"] for c in doc["conflicts"]] == ["$39.990"]


async def test_replace_file_reindexes(client, tenant):
    await setup_catalog(client, tenant)
    doc_id = (await upload(client, tenant, "guia.docx", make_docx("$32.000"))).json()["id"]
    await run_pending()
    r = await client.put(
        f"/admin/knowledge/documents/{doc_id}/file",
        headers=tenant["headers"],
        files={"file": ("guia-v2.docx", make_docx("$35.000"), "application/octet-stream")},
    )
    assert r.status_code == 202
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["filename"] == "guia-v2.docx" and doc["conflict_count"] == 0
    assert all(c["status"] == "resolved" for c in doc["conflicts"])


async def test_upload_validation(client, tenant):
    assert (await upload(client, tenant, "virus.exe", b"MZ")).status_code == 415
    assert (await upload(client, tenant, "empty.txt", b"")).status_code == 422
    assert (await upload(client, tenant, "a.txt", b"hola")).status_code == 202
    assert (await upload(client, tenant, "b.txt", b"hola")).status_code == 409  # same content
    # a PDF without extractable text fails with an explanation
    buf = io.BytesIO()
    SimpleDocTemplate(buf).build([Table([[""]])])
    doc_id = (await upload(client, tenant, "scan.pdf", buf.getvalue())).json()["id"]
    await run_pending()
    doc = (await client.get(f"/admin/knowledge/documents/{doc_id}", headers=tenant["headers"])).json()
    assert doc["status"] == "failed" and "OCR" in doc["error"]


async def test_knowledge_is_tenant_isolated(client, root, tenant):
    other = await onboard_company(client, root, "otra")
    await add_service_and_pro(client, other, name="Secret Spa Ritual", price=99000)
    await upload(client, other, "secreto.txt", b"El ritual secreto incluye oro de 24 quilates.")
    await run_pending()
    res = (
        await client.get("/admin/knowledge/search", headers=tenant["headers"], params={"q": "ritual secreto oro"})
    ).json()
    assert all("oro" not in r["content"] and "Secret Spa" not in r["content"] for r in res)
    cid = tenant["company"]["id"]
    res = (
        await client.post(
            f"/internal/companies/{cid}/knowledge/search", headers=INTERNAL, json={"query": "Secret Spa Ritual"}
        )
    ).json()["results"]
    assert all("Secret Spa" not in r["content"] for r in res)


async def test_branch_specific_documents(client, tenant):
    h = tenant["headers"]
    north = (await client.post("/admin/branches", headers=h, json={"name": "Norte", "slug": "norte"})).json()["id"]
    files = {"file": ("norte.txt", "En la sucursal Norte hay estacionamiento subterráneo.".encode(), "text/plain")}
    await client.post("/admin/knowledge/documents", headers=h, files=files, data={"branch_id": north})
    await run_pending()
    cid = tenant["company"]["id"]

    async def q(branch):
        body = {"query": "estacionamiento subterráneo", **({"branch_id": branch} if branch else {})}
        return (await client.post(f"/internal/companies/{cid}/knowledge/search", headers=INTERNAL, json=body)).json()[
            "results"
        ]

    assert any("subterráneo" in r["content"] for r in await q(north))
    assert not any("subterráneo" in r["content"] for r in await q(tenant["branch_id"]))


@respx.mock
async def test_nvidia_embedder_request_contract(monkeypatch):
    from app.config import get_settings
    from app.knowledge import embeddings

    monkeypatch.setattr(get_settings(), "nvidia_api_key", "nvapi-test")
    route = respx.post("https://integrate.api.nvidia.com/v1/embeddings").mock(
        side_effect=[
            httpx.Response(429, json={}),  # free tier throttling -> retried
            httpx.Response(
                200, json={"data": [{"index": 1, "embedding": [0.2] * 1024}, {"index": 0, "embedding": [0.1] * 1024}]}
            ),
            httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.3] * 10}]}),
        ]
    )
    real_sleep = embeddings.asyncio.sleep
    monkeypatch.setattr(embeddings.asyncio, "sleep", lambda s: real_sleep(0))
    emb = embeddings.NvidiaEmbedder()
    vecs = await emb.embed_documents(["a", "b"])
    assert vecs[0][0] == 0.1 and vecs[1][0] == 0.2  # order by index
    body = __import__("json").loads(route.calls[1].request.content)
    assert body["input_type"] == "passage" and body["model"] == "baai/bge-m3"
    assert route.calls[1].request.headers["Authorization"] == "Bearer nvapi-test"
    with pytest.raises(embeddings.EmbeddingError, match="1024"):
        await emb.embed_query("q")
