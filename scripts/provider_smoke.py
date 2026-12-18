"""Explicit, synthetic, Windows-only qualification. Never load the user's library or saved settings."""
import argparse
import asyncio
from contextlib import aclosing
import json
import logging
from pathlib import Path
import tempfile
import threading
import time

import httpx

from backend.product.compact import Compact, MINI
from tests.product.conftest import AppConfig, Harness, TestClient, create_app, pdf_bytes
from tests.product.test_visuals import ask_about, new_conversation, regions, upload


class Budget:
    def __init__(self):
        self.lock = threading.Lock()
        self.posts = {"embedding": 0, "generation": 0}
        self.stop = False

    def before(self, request, kind):
        with self.lock:
            if self.stop:
                raise RuntimeError("stopped")
            if request.method == "POST":
                if self.posts[kind] >= 5 or len(request.content) > 2_000_000:
                    raise RuntimeError("limit")
                if kind == "generation":
                    body = json.loads(request.content)
                    if body.get("max_completion_tokens", body.get("max_tokens", 1024)) > 512:
                        raise RuntimeError("limit")
                self.posts[kind] += 1

    def after(self, response):
        print("HTTP", response.status_code, flush=True)
        self.stop |= not response.is_success
        return response


class Inference(httpx.AsyncHTTPTransport):
    async def handle_async_request(self, request):
        budget.before(request, "generation")
        return budget.after(await super().handle_async_request(request))


class Embeddings(httpx.HTTPTransport):
    def handle_request(self, request):
        budget.before(request, "embedding")
        return budget.after(super().handle_request(request))


async def cancel(gen):
    start = time.monotonic()
    async with aclosing(gen.stream(gen.reference, [{"role": "user", "content": "Count from 1 to 80."}],
                                   options={"temperature": 0.2, "num_predict": 256})) as stream:
        async for part in stream:
            if part.get("content"):
                print("first text ms", round(1000 * (time.monotonic() - start)))
                break
        else:
            raise ValueError("empty")
    print("closed before done", await anext(stream, None) is None)


def report(events, expected, page, started):
    result = events[-1]["message"]
    hits = [s for s in result["sources"] if s["page"] == page and s["rects"]]
    print("ms", round(1000 * (time.monotonic() - started)), "events", len(events),
          "complete", result["status"] == "complete", "answer", expected in result["content"].lower(),
          "cited", any(s.get("cited") for s in hits), "viewed", any(s.get("viewed") for s in hits))
    for notice in result.get("notices", []):
        if notice["code"] == "token_usage":
            print("tokens", [int(n) for n in notice["message"].split() if n.isdigit()])


def run(h, args):
    import winreg
    s = h.app.app_state.services
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as env:
        key = winreg.QueryValueEx(env, args.provider.upper() + "_API_KEY")[0].strip()

    def choose(slot, allowed):
        slot.provider, slot._key = args.provider, key
        slot.transport = Inference()
        found = asyncio.run(slot.discover({"provider": args.provider, "details": True}))
        slot.model = next(name for name in allowed if name in found)
        print("listed", len(found), "selected", slot.model, found[slot.model])

    gen = s.chat.generation
    gemini = args.provider == "Gemini"
    choose(gen, args.allow_generation)
    semantic = s.embeddings.semantic
    if args.allow_embedding:
        choose(semantic.cloud, args.allow_embedding)
        semantic.cloud.transport = Embeddings()
    if args.compact:
        semantic.local[MINI] = Compact(args.compact, MINI)
    encoder = MINI if args.compact else semantic.name
    s.settings.update({"keyword_only": not encoder, "embedding_model": encoder,
                       "retrieval_mode": "text", "context_window": 4096, "max_answer_tokens": 512})
    s.indexer.invalidate_models()
    if args.pdf:
        doc = h.upload(pdf_bytes("The rescue boat has a blue hull.",
                                 "The emergency physician arrived in an ambulance at 14:35."))
        ready = h.wait_document(doc["id"])
        print("ready", ready["status"] == "ready", "embedding failure", bool(semantic.failure))
        if budget.stop or ready["status"] != "ready":
            raise ValueError("index")
        if encoder:
            for probe in ("doctor", "emergency doctor"):
                started = time.monotonic()
                hits = s.retriever.search([probe], [s.library.get(doc["id"])], encoder, 2)
                print("retrieval ms", round(1000*(time.monotonic()-started)), "top page", hits[0].page,
                      "dense", hits[0].dense is not None, "lexical", hits[0].lexical_rank is not None)
        cid = h.post("/api/conversations", {"document_ids": [doc["id"]]}).json()["id"]
        started = time.monotonic()
        question = "When did the doctor reach the scene?" if encoder else "When did the emergency physician arrive?"
        report(h.ask(cid, question + " Cite the source."), "14:35", 2, started)
    if gemini and args.figure and not budget.stop:
        s.chat.vision.provider, s.chat.vision.model, s.chat.vision._key = gen.provider, gen.model, key
        s.chat.vision.transport = Inference()
        doc = upload(h)
        rect = next(r["rect"] for r in regions(h, doc["id"]) if r["kind"] == "drawing")
        started = time.monotonic()
        report(ask_about(h, new_conversation(h), doc["id"], rect,
                         "Which year has the tallest bar in this chart? Cite the figure."), "2022", 1, started)
    if args.cancel and not budget.stop:
        asyncio.run(cancel(gen))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("provider", choices=["Groq", "Gemini"])
    parser.add_argument("--confirm-free", required=True, action="store_true")
    parser.add_argument("--allow-generation", nargs="+", required=True)
    encoders = parser.add_mutually_exclusive_group()
    encoders.add_argument("--allow-embedding", nargs="+")
    encoders.add_argument("--compact", type=Path)
    for flag in ("pdf", "figure", "cancel"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    if args.provider == "Groq" and (args.allow_embedding or args.figure):
        parser.error("text only")
    logging.disable(logging.CRITICAL)
    budget = Budget()
    try:
        with tempfile.TemporaryDirectory(dir=Path(".local-temp").resolve(), ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            config = AppConfig.from_environment({}, library_dir=root / "library", state_dir=root / "state",
                                                temp_dir=root / "tmp", frontend_dist=root / "dist",
                                                ollama_url="http://127.0.0.1:1")
            app = create_app(config)
            with TestClient(app, base_url="http://127.0.0.1:5173") as client:
                run(Harness(client, None, config, app), args)
    except Exception as error:
        import traceback
        print("stopped", type(error).__name__, [(x.name, x.lineno) for x in traceback.extract_tb(error.__traceback__)][-6:])
        raise SystemExit(1) from None
    finally:
        print(budget.posts)
