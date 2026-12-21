"""Only synthetic values and in-process transports. No real network."""
import asyncio
import json
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from backend.product.generation import BASE, Generation, protect
from backend.product.ollama import OllamaError
from .conftest import HEADERS


def test_switch_and_replacement(harness):
    s = harness.app.app_state.services
    g = s.chat.generation
    keys = {name: secrets.token_hex() for name in BASE}
    order = ["xAI", "Gemini", *BASE]
    for provider in order:
        g.configure(dict(provider=provider, key=keys[provider], model=provider.lower()))
    for provider in reversed(order):
        g.configure(dict(provider=provider, key=""))
        assert g.model == provider.lower()
        assert g.credentials({"provider": provider}) == (provider, keys[provider])
    g.configure(dict(provider="Ollama"))
    g.configure(dict(provider="Gemini", model="other"))
    g.configure(dict(provider="xAI", key=secrets.token_hex()))
    assert g.credentials({"provider": "xAI"})[1] != keys["xAI"]
    assert g.credentials({"provider": "Gemini"})[1] == keys["Gemini"]
    g.configure(dict(provider="Gemini", remove_key=True))
    assert g.provider == "xAI"
    with pytest.raises(OllamaError):
        g.credentials({"provider": "Gemini"})
    restored = Generation(s.db, False)
    assert restored.public()["profiles"]["xAI"]["has_key"] == (sys.platform == "win32")
    assert not restored.public()["profiles"]["Gemini"]["has_key"]
    assert not Generation(s.db, True).public()["profiles"]
    with s.db.connect() as db:
        dump = str(list(db.iterdump()))
    for secret in keys.values():
        assert secret not in dump and secret not in str(g.public())


@pytest.mark.parametrize("failure", [401, 403, 429, 503, None])
def test_failure_and_slots(harness, failure):
    s = harness.app.app_state.services
    g = s.chat.generation
    def reject(request):
        if not failure:
            raise httpx.ConnectError("offline")
        return httpx.Response(failure)
    g.transport = httpx.MockTransport(reject)
    slots = [s.chat.vision, s.embeddings.semantic.cloud, g]
    for slot in slots:
        slot.configure(dict(provider="Gemini", key=secrets.token_hex(), model=slot.slot))
    before = [slot.public() for slot in slots]
    settings = s.settings.get()
    client = harness.client
    assert client.put("/api/settings", headers=HEADERS, json={"keyword_only": True}).is_success
    assert client.put("/api/generation", headers=HEADERS, json={"provider":"xAI","model":"m","key":secrets.token_hex()}).is_success
    with pytest.raises(OllamaError):
        asyncio.run(g.discover({"provider": "Gemini"}))
    assert g.credentials({"provider": "Gemini"})[1]
    assert [slot.public() for slot in slots[:2]] == before[:2]
    assert s.settings.get().embedding_model == settings.embedding_model
    assert client.put("/api/generation", headers=HEADERS, json={"provider":"Ollama","slot":"bogus"}).status_code == 400
    assert g.provider == "xAI"


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows DPAPI")
def test_legacy_restart_and_endpoint(harness, monkeypatch):
    db = harness.app.app_state.services.db
    legacy = db.path.parent / "generation.dpapi"
    secret = secrets.token_hex()
    legacy.write_bytes(protect(json.dumps(["xAI", secret]).encode()))
    with db.transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", ("generation", json.dumps(["xAI", "grok"])))
    first = "http://127.0.0.1:8888/v1"
    monkeypatch.setenv("RAG_PDF_COMPATIBLE_URL", first)
    g = Generation(db, False)
    assert g.credentials(dict(provider="xAI"))[1] == secret
    g.configure(dict(provider=first, key=secrets.token_hex(), model="local"))
    second = first.replace("8888", "9999")
    monkeypatch.setenv("RAG_PDF_COMPATIBLE_URL", second)
    g = Generation(db, False)
    assert g.provider == "Endpoint unavailable"
    with pytest.raises(OllamaError):
        g.credentials(dict(provider=second))
    g.configure(dict(provider="xAI"))
    assert g.credentials(dict(provider="xAI"))[1] == secret
    g.configure(dict(provider="xAI", remove_key=True))
    with pytest.raises(OllamaError):
        Generation(db, False).credentials(dict(provider="xAI"))


def test_transaction_and_switch_during_stream(harness):
    g = harness.app.app_state.services.chat.generation
    def save(name):
        g.configure(dict(provider=name, key=secrets.token_hex(), model=name.lower()))
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(save, BASE))
    assert set(g.public()["profiles"]) == set(BASE)
    g.configure(dict(provider="xAI"))
    before = g.public()
    with g.db.transaction() as conn:
        conn.execute("CREATE TRIGGER stop_profile BEFORE INSERT ON settings WHEN NEW.key='generation' "
                     "BEGIN SELECT RAISE(ABORT, 'interrupted'); END")
    with pytest.raises(OllamaError):
        g.configure(dict(provider="Gemini", model="uncommitted"))
    assert g.public() == before
    with g.db.transaction() as conn:
        conn.execute("DROP TRIGGER stop_profile")
    key = g.credentials(dict(provider="xAI"))[1]
    def switch(request):
        g.configure(dict(provider="Gemini"))
        assert request.url.host == "api.x.ai" and request.headers["authorization"] == "Bearer " + key
        assert json.loads(request.content)["model"] == "xai"
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
    g.transport = httpx.MockTransport(switch)
    async def run():
        return [p async for p in g.stream(g.reference, [], options={"num_predict": 20, "temperature": 0.2})]
    assert asyncio.run(run())[0]["content"] == "ok" and g.provider == "Gemini"
