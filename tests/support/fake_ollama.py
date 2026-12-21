"""A deterministic stand-in for the Ollama HTTP API, for tests only.

It implements the endpoints RAG-PDF uses with predictable behaviour:
embeddings are hashed bag-of-words vectors (so lexically similar text is
similar), and chat answers quote the first excerpt of the prompt and cite it.
It never runs a model; product claims are verified against real Ollama.
"""

from __future__ import annotations

import asyncio
import base64
from contextlib import contextmanager
import hashlib
import json
import math
import re
import socket
import threading
import time
from pathlib import Path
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


_COLOURS = {"red": (214, 30, 30), "green": (24, 150, 60), "blue": (28, 70, 200), "black": (10, 10, 10),
            "yellow": (240, 200, 20), "purple": (130, 40, 160)}


def seen_in(image: str) -> str:
    """What the fake multimodal model "sees": the dominant ink colour of the real picture it was sent."""
    import pymupdf

    pixmap = pymupdf.Pixmap(base64.b64decode(image, validate=True))
    counts: dict[str, int] = {}
    step = max(1, min(pixmap.width, pixmap.height) // 64)
    for y in range(0, pixmap.height, step):
        for x in range(0, pixmap.width, step):
            pixel = pixmap.pixel(x, y)[:3]
            if min(pixel) > 225:
                continue  # paper
            name = min(_COLOURS, key=lambda c: sum((a - b) ** 2 for a, b in zip(_COLOURS[c], pixel)))
            counts[name] = counts.get(name, 0) + 1
    return max(counts, key=counts.__getitem__) if counts else "white"


class FakeOllama:
    def __init__(self) -> None:
        self.models: list[dict[str, Any]] = [
            {"name": "fake-chat:1b", "model": "fake-chat:1b", "size": 1_000_000_000,
             "details": {"family": "fake", "parameter_size": "1B", "quantization_level": "Q4"}, "capabilities": ["completion"]},
            {"name": "nomic-embed-text:latest", "model": "nomic-embed-text:latest", "size": 274_000_000,
             "digest": "a" * 64, "details": {"family": "nomic-bert", "parameter_size": "137M", "quantization_level": "F16"},
             "capabilities": ["embedding"]},
        ]
        self.chat_requests: list[dict[str, Any]] = []
        self.embed_calls = 0
        # Pictures embedded, by model; and models that fail or ignore pictures.
        self.image_inputs: dict[str, int] = {}
        self.text_inputs: dict[str, int] = {}
        self.fail_images: set[str] = set()
        self.pixel_blind: set[str] = set()
        self.image_delay = 0.0
        self.embed_delay = 0.0
        self.token_delay = 0.0
        self.fail_embed: str | None = None
        self.fail_embed_models: set[str] = set()
        self.fail_chat: str | None = None
        self.answer: str | None = None
        # Replies to structured (JSON schema) requests: called with the request body.
        self.structured: Any = None
        self.cancelled_streams = 0
        self.version = "0.0.0-fake"
        # Models that list "vision" but cannot actually read an image, and what a seeing model reads.
        self.blind: set[str] = set()
        # Thinking: what a thinking model reasons before answering, and the values /api/show reports.
        self.thought = "First weigh the question. Then answer it."
        self.thinking_values: dict[str, list] = {}
        self.check_reply = "KITE 47"
        self.lock = threading.Lock()

    def add_vision_model(self, name: str = "fake-vision:1b", size: int = 900_000_000, *, blind: bool = False) -> str:
        self.models.append({"name": name, "model": name, "size": size,
                            "digest": hashlib.sha256(name.encode()).hexdigest(),
                            "details": {"family": "fake", "parameter_size": "1B", "quantization_level": "Q4"},
                            "capabilities": ["completion", "vision"]})
        if blind:
            self.blind.add(name)
        return name

    def add_thinking_model(self, name: str = "fake-thinker:1b", values: list | None = None, size: int = 1_500_000_000,
                           parameter_size: str = "2B") -> str:
        self.models.append({"name": name, "model": name, "size": size,
                            "details": {"family": "fake", "parameter_size": parameter_size, "quantization_level": "Q4"},
                            "capabilities": ["completion", "thinking"]})
        self.thinking_values[name] = values if values is not None else [False, True]
        return name

    def add_multimodal_model(self, name: str = "fake-multi:1b", digest: str = "c" * 64) -> str:
        """One model for text and pictures, in one space: a picture embeds like its colour's name."""
        self.models.append({"name": name, "model": name, "size": 700_000_000, "digest": digest,
                            "details": {"family": "fake", "parameter_size": "300M", "quantization_level": "Q8"},
                            "capabilities": ["embedding", "vision"]})
        return name

    @property
    def check_requests(self) -> list[dict[str, Any]]:
        """The one-off "can you read this image" requests."""
        return [body for body in self.chat_requests if _is_check(body)]

    @property
    def answer_requests(self) -> list[dict[str, Any]]:
        """Answer streams only (structured requests, such as titles, are left out)."""
        return [body for body in self.chat_requests if "format" not in body and not _is_check(body)]

    @property
    def title_requests(self) -> list[dict[str, Any]]:
        return [body for body in self.chat_requests if "title" in body.get("format", {}).get("required", [])]

    def app(self) -> Starlette:
        async def version(_request: Request) -> JSONResponse:
            return JSONResponse({"version": self.version})

        async def tags(_request: Request) -> JSONResponse:
            return JSONResponse({"models": self.models})

        async def show(request: Request) -> JSONResponse:
            body = await request.json()
            for model in self.models:
                if model["name"] == body.get("model"):
                    shown = {"capabilities": model["capabilities"]}
                    if model["name"] in self.thinking_values:
                        shown["thinking"] = {"values": self.thinking_values[model["name"]], "default": True}
                    return JSONResponse(shown)
            return JSONResponse({"error": "model not found"}, status_code=404)

        async def embed(request: Request) -> JSONResponse:
            body = await request.json()
            with self.lock:
                self.embed_calls += 1
            if self.fail_embed:
                return JSONResponse({"error": self.fail_embed}, status_code=500)
            if body.get("model") in self.fail_embed_models:
                return JSONResponse({"error": "simulated embedding failure"}, status_code=500)
            selected = next((model for model in self.models
                             if model["name"] == body.get("model") and "embedding" in model["capabilities"]), None)
            if selected is None:
                return JSONResponse({"error": f"model '{body.get('model')}' not found"}, status_code=404)
            if self.embed_delay:
                await asyncio.sleep(self.embed_delay)
            inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
            dimension = selected.get("test_dimension", DIM)
            name = body["model"]
            pictures = [item for item in inputs if isinstance(item, dict)]
            if pictures:
                if "vision" not in selected["capabilities"]:
                    return JSONResponse({"error": "model does not support media embeddings"}, status_code=501)
                if name in self.fail_images:
                    return JSONResponse({"error": "simulated media failure"}, status_code=500)
                if self.image_delay:
                    await asyncio.sleep(self.image_delay)
            with self.lock:
                self.image_inputs[name] = self.image_inputs.get(name, 0) + len(pictures)
                self.text_inputs[name] = self.text_inputs.get(name, 0) + len(inputs) - len(pictures)
            words = [("a picture" if name in self.pixel_blind else seen_in(item["image"])) if isinstance(item, dict) else item
                     for item in inputs]
            return JSONResponse({"model": name, "embeddings": [hashed_embedding(text)[:dimension] for text in words]})

        async def chat(request: Request) -> Any:
            body = await request.json()
            self.chat_requests.append(body)
            if self.fail_chat:
                return JSONResponse({"error": self.fail_chat}, status_code=500)
            if not any(model["name"] == body.get("model") for model in self.models):
                return JSONResponse({"error": f"model '{body.get('model')}' not found, try pulling it first"}, status_code=404)
            prompt = body["messages"][-1]["content"]
            if _is_check(body):
                answer = "A grid of empty cells." if body["model"] in self.blind else self.check_reply
            elif "format" in body:
                answer = self.structured(body) if self.structured else _default_structured(body)
            else:
                answer = self.answer or _default_answer(prompt)
            words = answer.split(" ")

            reasons = body.get("think") not in (None, False) and "format" not in body

            async def stream() -> Any:
                try:
                    if reasons:
                        for piece in self.thought.split(" "):
                            if self.token_delay:
                                await asyncio.sleep(self.token_delay)
                            yield json.dumps({"message": {"role": "assistant", "content": "", "thinking": piece + " "}, "done": False}).encode() + b"\n"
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


def _is_check(body: dict[str, Any]) -> bool:
    last = body["messages"][-1]
    return bool(last.get("images")) and last.get("content", "").startswith("Read the text in this image.")


def _default_structured(body: dict[str, Any]) -> str:
    """A schema-shaped reply built from the request's own excerpts (for browser journeys)."""
    prompt = body["messages"][-1]["content"]
    excerpts = re.findall(r"^\[(\d+)\] \(page \d+\) ([^\n]+)", prompt, re.M)
    first = lambda text: re.split(r"(?<=[.!?])\s", text.strip())[0]  # noqa: E731
    required = body.get("format", {}).get("required", [])
    if "summary" in required:
        return json.dumps({"summary": f"{first(excerpts[0][1])} [{excerpts[0][0]}]" if excerpts else "",
                           "key_points": [f"{first(text)} [{n}]" for n, text in excerpts[:4]],
                           "questions": ["What does this document describe?", "Which measurements does it report?"]})
    if "cards" in required:
        cards = []
        for n, text in excerpts:
            words = first(text).rstrip(".").split()
            if len(words) >= 6:
                cards.append({"question": f"Complete: {' '.join(words[:len(words) // 2])} …?", "answer": " ".join(words[len(words) // 2:]),
                              "excerpt": int(n)})
        return json.dumps({"cards": cards})
    if "problem" in required:  # Compare's relationship audit: confirms, unless a test scripts otherwise.
        asked = re.search(r"^Field: (.*)$", prompt, re.M)  # a real description names the property it found
        return json.dumps({"describes": f"the {asked.group(1).lower() if asked else 'value'} stated", "problem": "none"})
    if "others" in required:
        return json.dumps({"others": []})
    if "title" in required:
        source = re.search(r"^Selected passage: (.*)$", prompt, re.M) or re.search(r"^Question: (.*)$", prompt, re.M)
        words = [word for word in re.findall(r"[A-Za-z0-9]+", source.group(1) if source else "")
                 if word.lower() not in {"what", "is", "the", "a", "an", "of", "how", "does", "do", "in", "to", "and", "why",
                                         "was", "were", "explain", "selected", "passage"}]
        return json.dumps({"title": " ".join(word.capitalize() for word in words[:4])})
    if "found" in required:
        field = re.search(r"Field to extract: (.*)$", prompt)
        token = (field.group(1).split() or [""])[0].lower() if field else ""
        for n, text in excerpts:
            if token and token in text.lower():
                return json.dumps({"found": True, "value": first(text), "excerpt": int(n)})
        return json.dumps({"found": False, "value": "", "excerpt": 1})
    return "{}"


_TECHNICAL = Path(__file__).with_name("technical_answer.md")


def _default_answer(prompt: str) -> str:
    # A question that asks for the "technical sample" gets a university-level answer with mathematics, code and a wide table.
    if "technical sample" in prompt.lower():
        return _TECHNICAL.read_text(encoding="utf-8")
    typed = re.search(r"^\[(T\d+)\] Passage[^\n]*\n([^\n]+)", prompt, re.MULTILINE)
    if typed:
        return f"According to the passage, {typed.group(2)} [{typed.group(1)}]"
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
    parser.add_argument("--vision", action="store_true", help="also offer a model that takes images")
    parser.add_argument("--thinking", action="store_true", help="also offer a model that can think")
    parser.add_argument("--multimodal", action="store_true", help="also offer a model that embeds text and pictures")
    parser.add_argument("--answer-file", help="reply to every ordinary chat question with this UTF-8 text (visual review of long answers)")
    args = parser.parse_args()
    fake = FakeOllama()
    fake.token_delay = args.token_delay
    if args.answer_file:
        with open(args.answer_file, encoding="utf-8") as handle:
            fake.answer = handle.read()
    if args.vision:
        # Larger than the text model, so it is not picked for ordinary chat.
        fake.add_vision_model(size=2_000_000_000)
    if args.multimodal:
        fake.add_multimodal_model()
    if args.thinking:
        # Described as smaller, so it is only used when chosen.
        fake.add_thinking_model(parameter_size="0.5B", size=500_000_000)
    uvicorn.run(fake.app(), host="127.0.0.1", port=args.port, log_level="warning")
