import asyncio
import json

import httpx
import pytest

from backend.product.generation import Generation, custom_endpoint
from backend.product.ollama import OllamaError
from backend.product.semantic import Semantic
from .conftest import HEADERS, pdf_bytes
from .test_generation_cloud import response
from .test_visuals import ask_about, new_conversation, picture, upload


def test_independent_embedding_and_generation(harness):
    s = harness.app.app_state.services
    sem = s.embeddings.semantic
    calls = []

    def vectors(request):
        assert request.headers["Authorization"] == "Bearer private-search"
        inputs = json.loads(request.content)["input"]
        calls.append(inputs)
        return httpx.Response(200, json={"model": "small", "data": [
            {"embedding": [1, 0]}, *[{"index": i, "embedding": [0, 1] if "iron" in x else [1, 0]}
                                     for i, x in enumerate(inputs[1:], 1)]]})

    sem.cloud.transport = httpx.MockTransport(vectors)
    body = {"slot": "embedding", "provider": "Gemini", "key": "private-search", "model": "small"}
    put = lambda data: harness.client.put("/api/generation", json=data, headers=HEADERS)
    assert put(body).status_code == 400
    assert put({**body, "authorize_indexing": True}).is_success
    doc = harness.upload(pdf_bytes("The iron tool.", "The quartz sensor."))
    ready = harness.wait_document(doc["id"])
    assert ready["status"] == "ready"
    hit = s.retriever.search(["instrument"], [ready], sem.name, 1)[0]
    assert hit.page == 2 and hit.dense is not None and hit.lexical_rank is None
    before = len(calls)
    for headers, suffix in [({}, ""), (HEADERS, "&preview=1")]:
        assert harness.client.get("/api/search?q=quartz" + suffix, headers=headers).json()["passages"]
    assert len(calls) == before
    for model in ("one", "two"):
        assert put({"provider": "Groq", "key": "private-answer", "model": model}).is_success
        assert s.library.get(doc["id"])["indexed_at"] == ready["indexed_at"]
    assert len(calls) == before
    assert "private-" not in harness.client.get("/api/status").text
    assert Generation(s.db, True, "embedding").reference is None
    sem.cloud.transport = httpx.MockTransport(lambda req: httpx.Response(200, json={
        "data": [{"embedding": [0, 1]}, {"index": 1, "embedding": [1, 0]}]}))
    with pytest.raises(OllamaError, match="embedding_model_changed"):
        sem.embed(sem.name, ["instrument"])
    assert Semantic(s.db, s.settings, False).failure
    with pytest.raises(OllamaError, match="embedding_paused"):
        sem.embed(sem.name, ["instrument"])
    assert s.retriever.search(["quartz"], [ready], sem.name, 1)[0].lexical_rank is not None


def test_vision_consent_and_routing(harness):
    s = harness.app.app_state.services
    s.settings.update({"keyword_only": True})
    doc = upload(harness)
    body = {"slot": "vision", "provider": "Gemini", "key": "vision-only", "model": "image"}
    assert harness.client.put("/api/generation", json=body, headers=HEADERS).status_code == 400
    body["authorize_regions"] = True
    assert harness.client.put("/api/generation", json=body, headers=HEADERS).is_success
    calls = []

    def answer(request):
        calls.append(json.loads(request.content)["messages"][-1]["content"])
        assert request.headers["Authorization"] == "Bearer vision-only"
        return response("Red [1].")

    s.chat.vision.transport = httpx.MockTransport(answer)
    events = ask_about(harness, new_conversation(harness), doc["id"], picture(harness, doc["id"])["rect"])
    assert events[-1]["message"]["sources"][0]["viewed"]
    assert len(calls) == 1 and calls[0][1]["image_url"]["url"].startswith("data:image/")
    assert s.chat.generation.reference is None


def test_capability_paging(harness):
    gen = harness.app.app_state.services.embeddings.semantic.cloud
    calls = []

    def page(request):
        assert request.headers["x-goog-api-key"] == "fixture" and "authorization" not in request.headers
        calls.append(request.url)
        if "pageToken" not in request.url.params:
            return httpx.Response(200, json={"models": [{"name": "models/text", "supportedGenerationMethods": ["generateContent"]}],
                                            "nextPageToken": "second"})
        return httpx.Response(200, json={"models": [{"name": "models/vector", "inputTokenLimit": 2048,
                                                    "supportedGenerationMethods": ["embedContent"]}]})

    gen.transport = httpx.MockTransport(page)
    for _ in range(2):
        assert asyncio.run(gen.discover({"provider": "Gemini", "key": "fixture", "details": True})) == {
            "vector": "Embeddings / 2,048 tokens"}
    assert len(calls) == 2


def test_operator_only_endpoint(monkeypatch):
    for url in ("https://internal/v1", "http://127.0.0.1:5197/v1", "http://127.0.0.1:8000/v1?secret",
                "http://localhost:8080/v1", "http://127.0.0.1:8000@remote/v1"):
        monkeypatch.setenv("RAG_PDF_COMPATIBLE_URL", url)
        assert custom_endpoint() is None
    monkeypatch.setenv("RAG_PDF_COMPATIBLE_URL", "http://127.0.0.1:8000/v1")
    assert custom_endpoint() == "http://127.0.0.1:8000/v1"


def test_no_automatic_cloud_retry_after_quota(harness):
    s = harness.app.app_state.services
    sem = s.embeddings.semantic
    calls = []

    def reject(request):
        calls.append(request.url.host)
        return httpx.Response(429)

    sem.cloud.transport = httpx.MockTransport(reject)
    body = {"slot": "embedding", "provider": "OpenAI", "key": "dummy",
            "model": "fixture", "authorize_indexing": True}
    assert harness.client.put("/api/generation", headers=HEADERS, json=body).is_success
    with pytest.raises(OllamaError, match="provider_limit"):
        sem.embed(sem.name, ["test"])
    with pytest.raises(OllamaError, match="embedding_paused"):
        sem.embed(sem.name, ["test"])
    assert calls == ["api.openai.com"]
    assert Semantic(s.db, s.settings, False).failure
    assert harness.client.put("/api/generation", headers=HEADERS, json=body).is_success
    assert not Semantic(s.db, s.settings, False).failure


def test_decoded_api_path_requires_header(harness):
    assert harness.client.put("/%61pi/settings", json={"keyword_only": True}).status_code == 403
