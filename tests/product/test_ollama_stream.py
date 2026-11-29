import asyncio

import httpx
import pytest

from backend.product.ollama import OllamaClient, OllamaError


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
