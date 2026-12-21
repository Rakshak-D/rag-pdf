"""Read-only standalone listener and an opt-in scoped surface inside the local engine."""
import argparse
from contextlib import aclosing
import json
import asyncio
from collections import deque
import hashlib
import secrets
import time

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from .api import read_json
from .chat import ChatError
from .embedding import active_model
from .ollama import OllamaError
from .config import AppConfig
from .db import Database, dumps, loads
from .library import Library, LibraryError, valid_document_id
from .retrieval import Retriever
from .security import BoundaryMiddleware

SCOPES = ("documents", "evidence", "ingest", "delete", "jobs", "figures", "models", "health", "generate", "hybrid")


def issue(db, scopes):
    identifier = secrets.token_hex(8)
    token = identifier + "." + secrets.token_urlsafe(32)
    with db.transaction() as conn:
        conn.execute("INSERT INTO settings(key, value) VALUES (?, ?)",
                     ("developer." + identifier, dumps([hashlib.sha256(token.encode()).hexdigest(), scopes])))
    return token


def revoke(db, identifier):
    with db.transaction() as conn:
        return conn.execute("DELETE FROM settings WHERE key=?", ("developer." + identifier,)).rowcount


def authorized(db, token, scope):
    identifier = token.partition(".")[0]
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", ("developer." + identifier,)).fetchone()
    if not row:
        return False
    digest, scopes = loads(row[0], ["", []])
    return secrets.compare_digest(digest, hashlib.sha256(token.encode()).hexdigest()) and scope in scopes


def developer_routes(config, db, services=None, product_routes=()):
    library = Library(db, config)
    retriever = Retriever(db, None)
    recent = deque()
    running = 0

    async def documents(_):
        rows = await run_in_threadpool(library.list)
        return JSONResponse([{k: d[k] for k in ("id", "title", "status", "page_count")} for d in rows])

    async def evidence(request):
        body = await read_json(request)
        query = body.get("query")
        ids = body.get("documents")
        limit = body.get("limit", 5)
        if (not isinstance(query, str) or not 1 <= len(query.strip()) <= 1000
                or not isinstance(ids, list) or not 1 <= len(ids) <= 16
                or any(not isinstance(i, str) or not valid_document_id(i) for i in ids)
                or type(limit) is not int or not 1 <= limit <= 16):
            return Response(status_code=400)
        docs = await run_in_threadpool(lambda: [library.get(i) for i in dict.fromkeys(ids)])
        if any(d["status"] != "ready" for d in docs):
            return Response(status_code=409)
        engine = retriever
        model = ""
        if request.url.path.endswith("/hybrid"):
            engine = services.retriever
            settings = services.settings.get()
            if not settings.keyword_only:
                models = await run_in_threadpool(engine.models)
                model = await run_in_threadpool(active_model, db, models, settings.embedding_model)
        hits = await run_in_threadpool(engine.search, [query], docs, model or "", limit)
        return JSONResponse([{"document_id": h.document_id, "page": h.page, "text": h.text, "rects": h.rects}
                             for h in hits])

    async def health(_):
        return JSONResponse({"status": "ok"})

    async def models(_):
        gen = services.chat.generation
        if gen.reference:
            catalog = await gen.discover({"provider": gen.provider, "details": True})
            return JSONResponse({"provider": gen.provider if gen.provider in ("Groq", "Gemini", "OpenAI", "Anthropic", "xAI", "OpenRouter")
                                 else "compatible", "models": catalog})
        installed = await run_in_threadpool(services.ollama.list_models)
        return JSONResponse({"provider": "Ollama", "models": {m.name: list(m.capabilities) for m in installed}})

    async def generate(request):
        body = await read_json(request)
        ids, query = body.get("documents"), body.get("query")
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 16
                or any(not isinstance(i, str) or not valid_document_id(i) for i in ids)
                or not isinstance(query, str) or not 1 <= len(query.strip()) <= 1000):
            return Response(status_code=400)
        docs = await run_in_threadpool(lambda: [library.get(i) for i in ids])
        if any(d["status"] != "ready" for d in docs):
            return Response(status_code=409)

        async def stream():
            chat = services.chat
            conversation = await run_in_threadpool(chat.create, None, "Developer request")
            cid = conversation["id"]
            try:
                await run_in_threadpool(chat.set_documents, cid, ids)
                async with aclosing(chat.answer(cid, query)) as events:
                    async for event in events:
                        yield json.dumps(event).encode() + b"\n"
            except (ChatError, OllamaError, LibraryError) as exc:
                yield json.dumps({"type": "error", "code": exc.code}).encode() + b"\n"
            finally:
                chat.delete(cid)

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    routes = []

    def add(path, method, permission, handler):
        class Scoped:
            async def __call__(self, scope, receive, send):
                nonlocal running
                request = Request(scope, receive)
                now = time.monotonic()
                while recent and recent[0] <= now - 60:
                    recent.popleft()
                if running >= 4 or len(recent) >= 60:
                    return await Response(status_code=429)(scope, receive, send)
                recent.append(now)
                headers = request.headers.getlist("authorization")
                if len(headers) != 1 or not headers[0].startswith("Bearer ") or len(headers[0]) > 128:
                    return await Response(status_code=401)(scope, receive, send)
                running += 1
                try:
                    if not await run_in_threadpool(authorized, db, headers[0][7:], permission):
                        return await Response(status_code=403)(scope, receive, send)
                    try:
                        response = await asyncio.wait_for(handler(request), 120 if permission == "ingest" else 30)
                    except asyncio.TimeoutError:
                        response = Response(status_code=408)
                    except (LibraryError, ChatError) as exc:
                        response = Response(status_code=exc.status)
                    except OllamaError:
                        response = Response(status_code=503)
                    await response(scope, receive, send)
                finally:
                    running -= 1

        routes.append(Route("/api/v1" + path, Scoped(), methods=[method]))

    add("/health", "GET", "health", health)
    add("/documents", "GET", "documents", documents)
    add("/evidence", "POST", "evidence", evidence)
    if services:
        add("/hybrid", "POST", "hybrid", evidence)
        add("/generate", "POST", "generate", generate)
        add("/models", "GET", "models", models)
        handlers = {route.path: route.endpoint for route in product_routes}
        doc = "/documents/{document_id:str}"
        for path, method, permission in [
            ("/documents", "POST", "ingest"), (doc, "GET", "documents"), (doc, "DELETE", "delete"),
            (doc + "/retry", "POST", "jobs"), (doc + "/cancel", "POST", "jobs"),
            (doc + "/pages/{page:int}/text", "GET", "evidence"),
            (doc + "/pages/{page:int}/regions", "GET", "figures"),
            (doc + "/pages/{page:int}/region", "GET", "figures"),
        ]:
            add(path, method, permission, handlers["/api" + path])
    return routes


def create_developer_app(config, db):
    app = Starlette(routes=developer_routes(config, db))
    return BoundaryMiddleware(app, allowed_hosts=frozenset({f"127.0.0.1:{config.port}"}), allowed_origins=frozenset())


def main():
    import uvicorn

    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(required=True, dest="action")
    commands.add_parser("issue").add_argument("scopes", choices=SCOPES, nargs="+")
    commands.add_parser("revoke").add_argument("id")
    commands.add_parser("serve")
    args = parser.parse_args()
    config = AppConfig.from_environment(port=5198)
    if not config.database_path.exists():
        parser.error("Start RAG-PDF first to initialize this library.")
    db = Database(config.database_path)
    if args.action == "issue":
        print(issue(db, args.scopes))
    elif args.action == "revoke":
        print("Revoked" if revoke(db, args.id) else "Unknown token")
    else:
        uvicorn.run(create_developer_app(config, db), host="127.0.0.1", port=config.port,
                    log_level="warning", access_log=False, ws="none")


if __name__ == "__main__":
    main()
