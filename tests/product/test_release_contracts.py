"""Provider limits, untrusted streams and retrieval corruption. No network calls."""
import asyncio
import json

import httpx
import pytest

from backend.product.generation import BASE
from backend.product.ollama import OllamaError

from .conftest import pdf_bytes


@pytest.mark.parametrize("provider", BASE)
def test_streamed_region_and_usage(harness, provider):
    vision = harness.app.app_state.services.chat.vision
    vision.configure({"provider": provider, "model": "sample", "key": "separate-key"})
    claude = provider == "Anthropic"
    requests = []

    def handle(request):
        requests.append(request)
        assert str(request.url) == BASE[provider] + ("/messages" if claude else "/chat/completions")
        body = json.loads(request.content)
        assert "separate-key" not in str(body)
        assert body.get("max_completion_tokens", body.get("max_tokens")) == 91
        part = body["messages"][-1]["content"][1]
        if claude:
            assert part["source"]["media_type"] == "image/png"
            assert part["source"]["data"] == "iVBORsample"
            assert request.headers["anthropic-version"] == "2023-06-01"
            return httpx.Response(200, text='data: {"message":{"usage":{"input_tokens":23}}}\n'
                                  'data: {"delta":{"type":"text_delta","text":"Blue"}}\n'
                                  'data: {"usage":{"output_tokens":7}}\ndata: {"type":"message_stop"}\n')
        assert part["image_url"]["url"] == "data:image/png;base64,iVBORsample"
        usage = {"usage": {"prompt_tokens": 23, "completion_tokens": 7}}
        tail = {"x_groq": usage} if provider == "Groq" else usage
        return httpx.Response(200, text=': keepalive\r\ndata: {"choices":[{"delta":{"content":"Blue"}}]}\r\n'
                              + "data: " + json.dumps(tail) + "\r\ndata: [DONE]\r\n")

    vision.transport = httpx.MockTransport(handle)

    async def run():
        turns = [{"role": "user", "content": "Color?", "images": ["iVBORsample"]}]
        return [part async for part in vision.stream(vision.reference, turns,
                                                     options={"num_predict": 91, "temperature": 0.1})]

    assert asyncio.run(run()) == [{"content": "Blue"}, {"done": True, "done_reason": None,
                                                     "input_tokens": 23, "output_tokens": 7}]
    assert len(requests) == 1


@pytest.mark.parametrize("failure", ["oversized", "interrupted", "http", "filtered"])
def test_provider_failure_and_timeout(harness, failure):
    gen = harness.app.app_state.services.chat.generation
    gen.configure({"provider": "OpenRouter", "model": "sample", "key": "test-secret"})
    calls = []

    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            if failure == "oversized":
                for _ in range(10):
                    calls.append("part")
                    yield b"x" * 131072
                return
            if failure == "filtered":
                yield b'data: {"choices":[{"finish_reason":"content_filter"}]}\ndata: [DONE]\n'
                return
            yield b'data: {"choices":[{"delta":{"content":"first"}}]}\n'
            raise httpx.ReadTimeout("test-secret")

    def handle(request):
        calls.append("request")
        return httpx.Response(429 if failure == "http" else 200, stream=Broken())

    gen.transport = httpx.MockTransport(handle)

    async def run():
        received = []
        with pytest.raises(OllamaError) as error:
            async for part in gen.stream(gen.reference, [], options={"num_predict": 50, "temperature": 0.1}):
                received.append(part)
        assert "test-secret" not in error.value.message
        assert error.value.code == {"http": "provider_limit", "interrupted": "provider_timeout"}.get(
            failure, "provider_interrupted")
        assert received == ([{"content": "first"}] if failure == "interrupted" else [])

    asyncio.run(run())
    assert calls.count("request") == 1 and calls.count("part") < 10


def test_discovery_and_selection_never_reflect_key(harness):
    gen = harness.app.app_state.services.chat.generation
    args = {"key": "secret-value", "provider": "OpenAI", "model": "prefix-secret-value"}
    gen.transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": [{"id": args["model"]}]}))
    assert not asyncio.run(gen.discover(args))
    with pytest.raises(OllamaError, match="provider_model"):
        gen.configure(args)


def test_damaged_vector_is_lexical_only(harness):
    s = harness.app.app_state.services
    doc = harness.wait_document(harness.upload(pdf_bytes("A quartz sensor."))["id"])
    with s.db.transaction() as conn:
        conn.execute("UPDATE chunks SET embedding=zeroblob(length(embedding)) WHERE document_id=?", (doc["id"],))
    hits = s.retriever.search(["quartz"], [doc], doc["embedding_model"], 4)
    assert hits and hits[0].lexical_rank and hits[0].dense is None and hits[0].rects
