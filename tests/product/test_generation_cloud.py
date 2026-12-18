import asyncio
import json

import httpx
import pytest

from backend.product.generation import BASE, Generation
from backend.product.ollama import OllamaError
from .conftest import HEADERS, pdf_bytes


def response(text="Quartz [1]."):
    return httpx.Response(200, text='data: '+json.dumps({"choices": [{"delta": {"content": text}}]})+'\n\ndata: [DONE]\n\n')


def test_cloud_keyword_without_ollama(harness, monkeypatch):
    services = harness.app.app_state.services
    calls = []

    def answer(request):
        calls.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer fixture-secret"
        return response()

    def offline(*args, **kwargs):
        raise OllamaError("ollama_unreachable")

    monkeypatch.setattr(services.ollama, "list_models", offline)
    monkeypatch.setattr(services.ollama, "version", offline)
    generation = services.chat.generation
    generation.transport = httpx.MockTransport(answer)
    client = harness.client
    assert client.put("/api/settings", headers=HEADERS, json={"keyword_only": True}).is_success
    body = {"provider": "OpenAI", "model": "fixture", "key": "fixture-secret"}
    assert client.put("/api/generation", json=body).status_code == 403
    result = client.put("/api/generation", headers=HEADERS, json=body)
    assert result.is_success and "fixture-secret" not in result.text
    assert "fixture-secret" not in client.get("/api/status").text
    doc = harness.upload(pdf_bytes("A page on iron.", "The sensor uses quartz crystal."))
    assert harness.wait_document(doc["id"])["status"] == "ready"
    conversation = harness.post("/api/conversations", {"document_ids": [doc["id"]]}).json()
    events = harness.ask(conversation["id"], "quartz")
    message = events[-1]["message"]
    assert message["status"] == "complete", events
    assert message["sources"][0]["page"] == 2 and message["sources"][0]["rects"]
    assert len(calls) == 1 and "quartz crystal" in str(calls)
    assert "fixture-secret" not in str(calls)
    assert "fixture-secret" not in str(events)
    assert not Generation(services.db, True).reference
    restored = Generation(services.db, False)
    assert restored.public() == generation.public() or not generation.public()["persistent"]
    assert client.put("/api/generation", headers=HEADERS, json={"provider": "Ollama"}).is_success
    assert not generation.file.exists() and not generation.reference


@pytest.mark.parametrize("provider", BASE)
def test_discovery_and_stream(harness, provider):
    gen = harness.app.app_state.services.chat.generation
    gen.configure({"provider": provider, "model": "sample", "key": "dummy"})
    claude = provider == "Anthropic"

    def handle(request):
        assert str(request.url).startswith(BASE[provider] + "/")
        assert request.headers["x-api-key" if claude else "Authorization"].endswith("dummy")
        if request.method == "GET":
            if claude and "after_id" not in request.url.params:
                return httpx.Response(200, json={"data": [{"id": "first"}], "last_id": "first", "has_more": True})
            return httpx.Response(200, json={"data": [{"id": "sample"}]})
        if claude:
            return httpx.Response(200, text='data: {"delta":{"type":"text_delta","text":"ok"}}\n\ndata: {"type":"message_stop"}\n')
        return response("ok")

    gen.transport = httpx.MockTransport(handle)

    async def run():
        assert await gen.discover({"provider": provider}) == (["first", "sample"] if claude else ["sample"])
        events = [e async for e in gen.stream(gen.reference, [{"role": "user", "content": "hi"}],
                                             options={"num_predict": 100, "temperature": 0.3})]
        assert events == [{"content": "ok"}, {"done": True, "done_reason": None}]

    asyncio.run(run())


@pytest.mark.parametrize("status", [302, 401, 429, 503])
def test_no_retry_or_redirect(harness, status):
    gen = harness.app.app_state.services.chat.generation
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(status, headers={"location": "https://example.invalid"}, text="dummy")

    gen.transport = httpx.MockTransport(handle)
    with pytest.raises(OllamaError) as error:
        asyncio.run(gen.discover({"provider": "Gemini", "key": "dummy"}))
    assert len(calls) == 1 and "dummy" not in error.value.message



def test_incomplete_stream_keeps_partial_and_does_not_retry(harness):
    gen = harness.app.app_state.services.chat.generation
    gen.configure({"provider": "OpenAI", "model": "sample", "key": "dummy"})
    calls = []

    def truncated(request):
        calls.append(request)
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')

    gen.transport = httpx.MockTransport(truncated)
    conversation = harness.post("/api/conversations").json()
    events = harness.ask(conversation["id"], "Explain gravity")
    assert events[-1]["type"] == "error" and events[-1]["code"] == "provider_interrupted"
    assert events[-1]["message_record"]["content"] == "partial"
    assert len(calls) == 1


def test_cancel_closes_stream(harness):
    gen = harness.app.app_state.services.chat.generation
    gen.configure({"provider": "OpenAI", "model": "sample", "key": "dummy"})

    async def run():
        waiting = asyncio.Event()
        closed = asyncio.Event()

        class Pending(httpx.AsyncByteStream):
            async def __aiter__(self):
                waiting.set()
                await asyncio.Event().wait()
                yield b""

            async def aclose(self):
                closed.set()

        gen.transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Pending()))
        stream = gen.stream(gen.reference, [], options={"num_predict": 40})
        task = asyncio.create_task(anext(stream))
        await asyncio.wait_for(waiting.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed.is_set()

    asyncio.run(run())


def test_keyword_toggle_keeps_vectors(harness):
    doc = harness.upload(pdf_bytes("A titanium sensor measures oxygen."))
    assert harness.wait_document(doc["id"])["status"] == "ready"
    services = harness.app.app_state.services

    def vectors():
        with services.db.connect() as conn:
            return [tuple(row) for row in conn.execute("SELECT id,embedding FROM chunks")]

    stored = vectors()
    assert stored and stored[0][1]
    for enabled in (True, False):
        assert harness.client.put("/api/settings", headers=HEADERS, json={"keyword_only": enabled}).is_success
        result = harness.client.get("/api/search?q=titanium").json()
        assert result["passages"][0]["page"] == 1
        assert result["semantic"] is not enabled
        assert vectors() == stored
