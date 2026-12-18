"""Opt-in loopback API. No UI routes, model calls or write operations on this listener."""
import argparse
import asyncio
from collections import deque
import hashlib
import secrets
import time

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .api import read_json
from .config import AppConfig
from .db import Database, dumps, loads
from .library import Library, LibraryError, valid_document_id
from .retrieval import Retriever
from .security import BoundaryMiddleware

SCOPES = ("documents", "evidence")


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


def create_developer_app(config, db):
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
        hits = await run_in_threadpool(retriever.search, [query], docs, "", limit)
        return JSONResponse([{"document_id": h.document_id, "page": h.page, "text": h.text, "rects": h.rects}
                             for h in hits])

    def guard(handler):
        async def dispatch(request):
            nonlocal running
            now = time.monotonic()
            while recent and recent[0] <= now - 60:
                recent.popleft()
            if running >= 4 or len(recent) >= 60:
                return Response(status_code=429)
            recent.append(now)
            headers = request.headers.getlist("authorization")
            if len(headers) != 1 or not headers[0].startswith("Bearer ") or len(headers[0]) > 128:
                return Response(status_code=401)
            running += 1
            try:
                if not await run_in_threadpool(authorized, db, headers[0][7:], handler.__name__):
                    return Response(status_code=403)
                return await asyncio.wait_for(handler(request), 15)
            except asyncio.TimeoutError:
                return Response(status_code=408)
            except LibraryError as exc:
                return Response(status_code=exc.status)
            finally:
                running -= 1
        return dispatch

    app = Starlette(routes=[Route("/api/v1/documents", guard(documents)),
                            Route("/api/v1/evidence", guard(evidence), methods=["POST"])])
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
