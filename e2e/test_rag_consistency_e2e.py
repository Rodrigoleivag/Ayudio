"""RAG through the whole stack: admin uploads a document with an outdated price; a WhatsApp customer
asks about the service; the assistant gets the document's descriptive content + the DATABASE price."""

import hashlib
import hmac
import json

import httpx
import pytest
import respx

from app.jobs.worker import run_pending
from app.main import app as core_app
from bot.core_client import CoreClient
from bot.engine.llm import LLMReply, ToolCall
from bot.main import Runtime, create_app
from bot.state import MemoryStore

GRAPH = "https://graph.facebook.com/v21.0"
pytestmark = pytest.mark.asyncio(loop_scope="session")


class KnowledgeLLM:
    """Calls search_knowledge, then answers by quoting what the tool returned."""

    async def complete(self, messages, tools):
        last = messages[-1]
        if last["role"] == "user":
            return LLMReply(
                None,
                [ToolCall("k1", "search_knowledge", json.dumps({"query": last["content"]}))],
            )
        results = json.loads(last["content"])["results"]
        return LLMReply(" || ".join(r["text"] for r in results))


@respx.mock
async def test_document_knowledge_is_served_and_outdated_prices_are_not():
    respx.route(host="core").pass_through()
    core = httpx.AsyncClient(transport=httpx.ASGITransport(app=core_app), base_url="http://core")
    token = (
        await core.post(
            "/auth/login",
            json={"email": "admin@bella.example", "password": "seed-password-123"},
        )
    ).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    doc = (
        "Masaje con piedras calientes\n\n"
        "El servicio Piedras Calientes 75 min usa basalto volcánico a 50 grados. Precio: $42.000.\n\n"
        "No se recomienda durante el embarazo."
    )
    r = await core.post(
        "/admin/knowledge/documents",
        headers=h,
        data={"title": "Ficha piedras"},
        files={"file": ("piedras.txt", doc.encode(), "text/plain")},
    )
    assert r.status_code == 202, r.text
    await run_pending()
    conflicts = (await core.get("/admin/knowledge/conflicts", headers=h)).json()
    assert [(c["document_value"], c["catalog_value"]) for c in conflicts] == [("$42.000", "$50.000")]

    await core.put(
        "/admin/channels/whatsapp",
        headers=h,
        json={
            "enabled": True,
            "external_id": "PN-BELLA",
            "credentials": {"access_token": "t"},
        },
    )
    runtime = Runtime(
        core=CoreClient(
            base_url="http://core",
            api_key="e2e-key",
            transport=httpx.ASGITransport(app=core_app),
        ),
        store=MemoryStore(),
        llm=KnowledgeLLM(),
        http=httpx.AsyncClient(),
    )
    bot = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(runtime)), base_url="http://bot")
    sent = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(return_value=httpx.Response(200, json={}))

    body = {
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "PN-BELLA"},
                            "messages": [
                                {
                                    "from": "56900000001",
                                    "id": "rag-1",
                                    "type": "text",
                                    "text": {
                                        "body": "¿Cuánto cuesta el masaje con piedras calientes y se puede embarazada?"
                                    },
                                }
                            ],
                        },
                    }
                ]
            }
        ]
    }
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(b"e2e-app-secret", raw, hashlib.sha256).hexdigest()
    assert (
        await bot.post(
            "/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"},
        )
    ).status_code == 200
    await runtime.drain()
    reply = [json.loads(c.request.content) for c in sent.calls if json.loads(c.request.content).get("type") == "text"][
        -1
    ]
    answer = reply["text"]["body"]
    assert "$50.000" in answer  # price from the database (catalog chunk)
    assert "$42.000" not in answer  # outdated document price is never served
    assert "embarazo" in answer  # descriptive document knowledge is served
    await bot.aclose()
    await core.aclose()
