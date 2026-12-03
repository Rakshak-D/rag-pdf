import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest

from backend.product.ollama import OllamaClient, OllamaError


def test_catalog_coalesces_but_digest_verification_observes_replacement():
    calls = []
    digest = "a" * 64

    def respond(request):
        calls.append(request.url.path)
        if request.url.path == "/api/show":
            assert json.loads(request.content)["model"] == "fixture:latest"
            return httpx.Response(200, json={"capabilities": ["embedding"] if digest[0] == "a" else ["completion"]})
        return httpx.Response(200, json={"models": [{"name": "fixture:latest", "size": 10, "digest": digest}]})

    client = OllamaClient("http://127.0.0.1", transport=httpx.MockTransport(respond))
    try:
        with ThreadPoolExecutor(4) as pool:
            assert all(result[0].can_embed for result in pool.map(lambda _: client.list_models(), range(4)))
        assert calls == ["/api/tags", "/api/show"]
        digest = "b" * 64
        assert client.embedding_digest("fixture:latest") == digest
        assert client.list_models()[0].can_chat
        assert calls == ["/api/tags", "/api/show", "/api/tags", "/api/show"]
    finally:
        if hasattr(client, "close"):
            client.close()


def test_slow_capability_lookup_does_not_block_fresh_digest_checks():
    showing, release = Event(), Event()
    digest = "a" * 64

    def respond(request):
        if request.url.path == "/api/show":
            showing.set()
            assert release.wait(5)
            return httpx.Response(200, json={"capabilities": ["embedding"]})
        return httpx.Response(200, json={"models": [{"name": "fixture:latest", "digest": digest}]})

    client = OllamaClient("http://127.0.0.1", transport=httpx.MockTransport(respond))
    with ThreadPoolExecutor(2) as pool:
        catalog = pool.submit(client.list_models)
        try:
            assert showing.wait(3)
            identity = pool.submit(client.embedding_digest, "fixture:latest")
            assert identity.result(timeout=2) == digest
        finally:
            release.set()
            catalog.result(timeout=5)
            client.close()


def test_chat_stream_rejects_eof_without_completion(monkeypatch):
    def respond(request):
        return httpx.Response(200, text='{"message":{"content":"Partial"},"done":false}\n')

    monkeypatch.setattr(
        OllamaClient,
        "_async_client",
        lambda self, **kwargs: httpx.AsyncClient(
            base_url="http://127.0.0.1", transport=httpx.MockTransport(respond)
        ),
    )

    async def consume():
        client = OllamaClient("http://127.0.0.1")
        stream = client.chat_stream("test", [], options={}, keep_alive="0", think=None)
        assert await anext(stream) == {"content": "Partial"}
        with pytest.raises(OllamaError, match="model_error"):
            await anext(stream)

    asyncio.run(consume())
