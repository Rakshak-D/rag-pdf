"""HTTP routes for the product application (all under ``/api``)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from . import __version__
from .chat import ChatError, ChatService
from .config import AppConfig
from .db import Database
from .indexer import Indexer
from .library import Library, LibraryError, valid_document_id
from .ollama import OllamaClient, OllamaError, valid_model_name
from .retrieval import Retriever
from .settings import (
    RECOMMENDED_CHAT_MODEL,
    RECOMMENDED_EMBEDDING_MODEL,
    SettingsError,
    SettingsStore,
    pick_chat_model,
    pick_embedding_model,
)


_MAX_JSON_BYTES = 256 * 1024


@dataclass
class Services:
    config: AppConfig
    db: Database
    ollama: OllamaClient
    settings: SettingsStore
    library: Library
    indexer: Indexer
    retriever: Retriever
    chat: ChatService
    research_error: str | None = None


def error(code: str, status: int, message: str = "") -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


async def read_json(request: Request) -> dict[str, Any]:
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise LibraryError("json_required", 415, "Send JSON.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _MAX_JSON_BYTES:
            raise LibraryError("request_too_large", 413)
    try:
        value = json.loads(body or b"{}")
    except ValueError as exc:
        raise LibraryError("json_invalid", 400, "The request body is not valid JSON.") from exc
    if not isinstance(value, dict):
        raise LibraryError("json_invalid", 400)
    return value


def ndjson(events: Any) -> StreamingResponse:
    async def body() -> Any:
        async for event in events:
            yield json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n"

    return StreamingResponse(body(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def build_routes(services: Services) -> list[Route]:
    s = services

    def guarded(handler: Any) -> Any:
        async def wrapper(request: Request) -> Response:
            try:
                return await handler(request)
            except (LibraryError, ChatError) as exc:
                return error(exc.code, exc.status, exc.message)
            except SettingsError as exc:
                return error("setting_invalid", 400, f"The value for {exc.field} is not valid.")
            except OllamaError as exc:
                return error(exc.code, 503, exc.message)
        return wrapper

    # -- status & models ---------------------------------------------
    async def health(_request: Request) -> Response:
        return JSONResponse({"status": "ok", "version": __version__})

    def status_payload() -> dict[str, Any]:
        settings = s.settings.get()
        ollama: dict[str, Any] = {"reachable": False, "version": None, "url": s.config.ollama_url, "error": None}
        models = []
        try:
            ollama["version"] = s.ollama.version()
            models = s.ollama.list_models()
            ollama["reachable"] = True
        except OllamaError as exc:
            ollama["error"] = exc.code
        chat_model = pick_chat_model(models, settings.chat_model) if ollama["reachable"] else None
        embedding_model = pick_embedding_model(models, settings.embedding_model) if ollama["reachable"] else None
        with s.db.connect() as conn:
            counts = conn.execute(
                "SELECT COUNT(*) AS total, SUM(status IN ('queued','processing')) AS active FROM documents").fetchone()
        return {
            "version": __version__,
            "ollama": ollama,
            "models": [model.public() for model in models],
            "chat_model": {"name": chat_model, "configured": settings.chat_model},
            "embedding_model": {"name": embedding_model, "configured": settings.embedding_model},
            "recommended": {"chat": RECOMMENDED_CHAT_MODEL, "embedding": RECOMMENDED_EMBEDDING_MODEL},
            "library": {"documents": counts["total"] or 0, "processing": counts["active"] or 0},
            "storage": {"library": str(s.config.library_dir), "data": str(s.config.state_dir)},
            "research_enabled": s.config.research_enabled and s.research_error is None,
            "research_error": s.research_error if s.config.research_enabled else None,
        }

    async def status(_request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(status_payload))

    async def pull_model(request: Request) -> Response:
        body = await read_json(request)
        name = body.get("name")
        if not valid_model_name(name):
            return error("model_name_invalid", 400, "Enter a model name such as nomic-embed-text.")

        async def events() -> Any:
            try:
                async for event in s.ollama.pull_stream(name):
                    yield {"type": "progress", **event}
                s.indexer.invalidate_models()
                yield {"type": "done", "name": name}
            except OllamaError as exc:
                yield {"type": "error", "code": exc.code, "message": exc.message}

        return ndjson(events())

    async def settings_get(_request: Request) -> Response:
        return JSONResponse(asdict(await run_in_threadpool(s.settings.get)))

    async def settings_put(request: Request) -> Response:
        body = await read_json(request)
        before = await run_in_threadpool(s.settings.get)
        updated = await run_in_threadpool(s.settings.update, body)
        if updated.embedding_model != before.embedding_model:
            s.indexer.invalidate_models()
        return JSONResponse(asdict(updated))

    # -- documents ------------------------------------------------------
    async def documents_list(_request: Request) -> Response:
        return JSONResponse({"documents": await run_in_threadpool(s.library.list)})

    async def documents_upload(request: Request) -> Response:
        media = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if media not in {"application/pdf", "application/octet-stream"}:
            return error("not_a_pdf", 415, "Upload a PDF file.")
        declared = request.headers.get("content-length")
        if declared is not None and declared.isdecimal() and int(declared) > s.config.max_upload_bytes:
            return error("file_too_large", 413, f"PDFs up to {s.config.max_upload_bytes // (1024 * 1024)} MB are supported.")
        raw_name = request.headers.get("x-filename", "")
        try:
            from urllib.parse import unquote

            filename = unquote(raw_name, errors="strict")
        except UnicodeDecodeError:
            filename = "Untitled.pdf"
        result = await s.library.import_stream(request.stream(), filename)
        s.indexer.wake()
        return JSONResponse({"document": result.document, "created": result.created}, status_code=201 if result.created else 200)

    async def document_get(request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(s.library.get, request.path_params["document_id"]))

    async def document_patch(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.library.rename, request.path_params["document_id"], body.get("title")))

    async def document_delete(request: Request) -> Response:
        document_id = request.path_params["document_id"]
        await run_in_threadpool(s.library.delete, document_id, s.indexer.cancel)
        s.retriever.forget(document_id)
        return Response(status_code=204)

    async def document_retry(request: Request) -> Response:
        document = await run_in_threadpool(s.library.retry, request.path_params["document_id"])
        s.indexer.wake()
        return JSONResponse(document)

    async def document_cancel(request: Request) -> Response:
        document_id = request.path_params["document_id"]
        await run_in_threadpool(s.library.get, document_id)
        await run_in_threadpool(s.indexer.request_cancel, document_id)
        return JSONResponse(await run_in_threadpool(s.library.get, document_id))

    async def document_file(request: Request) -> Response:
        document_id = request.path_params["document_id"]
        document = await run_in_threadpool(s.library.get, document_id)
        path = await run_in_threadpool(s.library.file_path, document_id)
        return FileResponse(path, media_type="application/pdf", headers={
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": "inline; filename*=UTF-8''" + _quote(document["filename"]),
        })

    async def document_page_text(request: Request) -> Response:
        page = request.path_params["page"]
        if not 1 <= page <= 100000:
            return error("page_not_found", 404)
        return JSONResponse(await run_in_threadpool(s.library.page_text, request.path_params["document_id"], page))

    # -- conversations --------------------------------------------------
    async def conversations_list(_request: Request) -> Response:
        return JSONResponse({"conversations": await run_in_threadpool(s.chat.list)})

    async def conversations_create(request: Request) -> Response:
        body = await read_json(request)
        documents = body.get("document_ids", [])
        title = body.get("title") if isinstance(body.get("title"), str) else None
        if not isinstance(documents, list) or not all(valid_document_id(item) for item in documents):
            return error("documents_invalid", 400)
        return JSONResponse(await run_in_threadpool(s.chat.create, documents, title), status_code=201)

    async def conversation_get(request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(s.chat.get, request.path_params["conversation_id"]))

    async def conversation_patch(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.chat.rename, request.path_params["conversation_id"], body.get("title")))

    async def conversation_delete(request: Request) -> Response:
        await run_in_threadpool(s.chat.delete, request.path_params["conversation_id"])
        return Response(status_code=204)

    async def conversation_documents(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.chat.set_documents, request.path_params["conversation_id"],
                                                    body.get("document_ids")))

    async def _stream_answer(conversation_id: str, question: str) -> Response:
        events = s.chat.answer(conversation_id, question)
        first = await events.__anext__()  # validation errors surface here as JSON, before streaming starts

        async def chained() -> Any:
            yield first
            async for event in events:
                yield event

        return ndjson(chained())

    async def message_create(request: Request) -> Response:
        body = await read_json(request)
        return await _stream_answer(request.path_params["conversation_id"], body.get("content"))

    async def message_retry(request: Request) -> Response:
        conversation_id = request.path_params["conversation_id"]
        question = await run_in_threadpool(s.chat.prepare_retry, conversation_id)
        return await _stream_answer(conversation_id, question)

    doc = "/api/documents/{document_id:str}"
    conv = "/api/conversations/{conversation_id:str}"
    table = [
        ("/api/health", health, ["GET"]),
        ("/api/status", status, ["GET"]),
        ("/api/models/pull", pull_model, ["POST"]),
        ("/api/settings", settings_get, ["GET"]),
        ("/api/settings", settings_put, ["PUT"]),
        ("/api/documents", documents_list, ["GET"]),
        ("/api/documents", documents_upload, ["POST"]),
        (doc, document_get, ["GET"]),
        (doc, document_patch, ["PATCH"]),
        (doc, document_delete, ["DELETE"]),
        (doc + "/retry", document_retry, ["POST"]),
        (doc + "/cancel", document_cancel, ["POST"]),
        (doc + "/file", document_file, ["GET"]),
        (doc + "/pages/{page:int}/text", document_page_text, ["GET"]),
        ("/api/conversations", conversations_list, ["GET"]),
        ("/api/conversations", conversations_create, ["POST"]),
        (conv, conversation_get, ["GET"]),
        (conv, conversation_patch, ["PATCH"]),
        (conv, conversation_delete, ["DELETE"]),
        (conv + "/documents", conversation_documents, ["PUT"]),
        (conv + "/messages", message_create, ["POST"]),
        (conv + "/retry", message_retry, ["POST"]),
    ]
    # Starlette matches the first route for a path; group methods per path.
    grouped: dict[str, dict[str, Any]] = {}
    for path, handler, methods in table:
        for method in methods:
            grouped.setdefault(path, {})[method] = guarded(handler)

    routes = []
    for path, handlers in grouped.items():
        async def dispatch(request: Request, _handlers: dict[str, Any] = handlers) -> Response:
            handler = _handlers.get(request.method) or (_handlers.get("GET") if request.method == "HEAD" else None)
            if handler is None:
                return error("method_not_allowed", 405)
            return await handler(request)
        routes.append(Route(path, dispatch, methods=sorted(set(handlers) | ({"HEAD"} if "GET" in handlers else set()))))
    return routes


def _quote(name: str) -> str:
    from urllib.parse import quote

    return quote(name, safe="")
