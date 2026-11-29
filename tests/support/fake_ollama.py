"""A deterministic stand-in for the Ollama HTTP API, for tests only.

It implements the endpoints RAG-PDF uses with predictable behaviour:
embeddings are hashed bag-of-words vectors (so lexically similar text is
similar), and chat answers quote the first excerpt of the prompt and cite it.
It never runs a model; product claims are verified against real Ollama.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import hashlib
import json
import math
import re
import socket
import threading
import time
from typing import Any, Iterator

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route
import uvicorn


DIM = 256
_WORD = re.compile(r"\w+", re.UNICODE)


def hashed_embedding(text: str) -> list[float]:
    vector = [0.0] * DIM
    for word in _WORD.findall(text.lower()):
        if word in {"search_document", "search_query"}:
            continue
        digest = hashlib.blake2b(word.encode("utf-8"), digest_size=4).digest()
        vector[int.from_bytes(digest, "little") % DIM] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


class FakeOllama:
    def __init__(self) -> None:
        self.models: list[dict[str, Any]] = [
            {"name": "fake-chat:1b", "model": "fake-chat:1b", "size": 1_000_000_000,
             "details": {"family": "fake", "parameter_size": "1B", "quantization_level": "Q4"}, "capabilities": ["completion"]},
            {"name": "nomic-embed-text:latest", "model": "nomic-embed-text:latest", "size": 274_000_000,
             "details": {"family": "nomic-bert", "parameter_size": "137M", "quantization_level": "F16"}, "capabilities": ["embedding"]},
        ]
        self.chat_requests: list[dict[str, Any]] = []
        self.embed_calls = 0
        self.embed_delay = 0.0
        self.token_delay = 0.0
        self.fail_embed: str | None = None
        self.fail_chat: str | None = None
        self.answer: str | None = None
        self.cancelled_streams = 0
        self.lock = threading.Lock()

    def app(self) -> Starlette:
        async def version(_request: Request) -> JSONResponse:
            return JSONResponse({"version": "0.0.0-fake"})

        async def tags(_request: Request) -> JSONResponse:
            return JSONResponse({"models": self.models})

        async def show(request: Request) -> JSONResponse:
            body = await request.json()
            for model in self.models:
                if model["name"] == body.get("model"):
                    return JSONResponse({"capabilities": model["capabilities"]})
            return JSONResponse({"error": "model not found"}, status_code=404)

        async def embed(request: Request) -> JSONResponse:
            body = await request.json()
            with self.lock:
                self.embed_calls += 1
            if self.fail_embed:
                return JSONResponse({"error": self.fail_embed}, status_code=500)
            if not any(model["name"] == body.get("model") and "embedding" in model["capabilities"] for model in self.models):
                return JSONResponse({"error": f"model '{body.get('model')}' not found"}, status_code=404)
            if self.embed_delay:
                await asyncio.sleep(self.embed_delay)
            inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
            return JSONResponse({"model": body["model"], "embeddings": [hashed_embedding(text) for text in inputs]})

        async def chat(request: Request) -> Any:
            body = await request.json()
            self.chat_requests.append(body)
            if self.fail_chat:
                return JSONResponse({"error": self.fail_chat}, status_code=500)
            if not any(model["name"] == body.get("model") for model in self.models):
                return JSONResponse({"error": f"model '{body.get('model')}' not found, try pulling it first"}, status_code=404)
            prompt = body["messages"][-1]["content"]
            answer = self.answer or _default_answer(prompt)
            words = answer.split(" ")

            async def stream() -> Any:
                try:
                    for index, word in enumerate(words):
                        if self.token_delay:
                            await asyncio.sleep(self.token_delay)
                        chunk = word if index == 0 else " " + word
                        yield json.dumps({"message": {"role": "assistant", "content": chunk}, "done": False}).encode() + b"\n"
                    yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True,
                                      "done_reason": "stop", "eval_count": len(words)}).encode() + b"\n"
                except asyncio.CancelledError:
                    with self.lock:
                        self.cancelled_streams += 1
                    raise

            return StreamingResponse(stream(), media_type="application/x-ndjson")

        async def pull(request: Request) -> Any:
            body = await request.json()
            name = body.get("model")

            async def stream() -> Any:
                for completed in (0, 50, 100):
                    yield json.dumps({"status": "downloading", "total": 100, "completed": completed}).encode() + b"\n"
                self.models.append({"name": name, "model": name, "size": 1, "details": {}, "capabilities": ["completion"]})
                yield json.dumps({"status": "success"}).encode() + b"\n"

            return StreamingResponse(stream(), media_type="application/x-ndjson")

        return Starlette(routes=[
            Route("/api/version", version), Route("/api/tags", tags), Route("/api/show", show, methods=["POST"]),
            Route("/api/embed", embed, methods=["POST"]), Route("/api/chat", chat, methods=["POST"]),
            Route("/api/pull", pull, methods=["POST"]),
        ])


def _default_answer(prompt: str) -> str:
    match = re.search(r"\[1\][^\n]*\n([^\n]+)", prompt)
    if match:
        sentence = re.split(r"(?<=[.!?])\s", match.group(1).strip())[0]
        return f"According to the document, {sentence} [1]"
    return "This is a general answer."


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def running_fake_ollama() -> Iterator[tuple[FakeOllama, str]]:
    fake = FakeOllama()
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(fake.app(), host="127.0.0.1", port=port, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        yield fake, f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


if __name__ == "__main__":  # Run standalone for browser end-to-end tests.
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=11555)
    parser.add_argument("--token-delay", type=float, default=0.0)
    args = parser.parse_args()
    fake = FakeOllama()
    fake.token_delay = args.token_delay
    uvicorn.run(fake.app(), host="127.0.0.1", port=args.port, log_level="warning")
