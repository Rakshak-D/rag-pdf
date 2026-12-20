"""HTTP routes for the product application (all under ``/api``)."""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
import importlib.util
import json
import subprocess
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from . import __version__
from .compact import MODELS
from .chat import ChatError, ChatService
from .config import AppConfig
from .db import Database
from .indexer import Indexer
from .library import Library, LibraryError, valid_document_id
from .notes import NotesStore
from .ollama import OllamaClient, OllamaError, valid_model_name
from .picture_search import PictureSearch
from .providers import EmbeddingBackend, embeds_images, embeds_text, is_multimodal, is_research
from .runtime import RuntimeErrorState
from .retrieval import Retriever
from .search import Search
from .studio import Studio
from . import thinking
from .memory import Memory
from .visuals import DEFAULT_SIDE, MODEL_SIDE, Visuals, clean_region, clean_shape, shape_bounds, vision_candidates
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
    notes: NotesStore
    search: Search
    studio: Studio
    research_error: str | None = None
    visuals: Visuals | None = None
    memory: Memory | None = None
    embeddings: EmbeddingBackend | None = None
    pictures: PictureSearch | None = None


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


async def streamed(events: Any) -> Response:
    """Stream a tool's events. Errors before the first event are ordinary JSON errors;
    later ones become a final ``error`` event, since the response has started."""
    first = await events.__anext__()

    async def chained() -> Any:
        yield first
        try:
            async for event in events:
                yield event
        except (LibraryError, ChatError) as exc:
            yield {"type": "error", "code": exc.code, "message": exc.message}
        except OllamaError as exc:
            yield {"type": "error", "code": exc.code, "message": exc.message}

    return ndjson(chained())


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
        research = s.embeddings.research.list_models() if s.embeddings and s.embeddings.research else []
        semantic = s.embeddings.semantic
        research += semantic.models()
        retrieval = None
        if not settings.keyword_only and (ollama["reachable"] or research) and s.pictures is not None:
            try:
                retrieval = s.pictures.status(models + research)
            except OllamaError:
                retrieval = None
        searchers = [{"name": model.name, "size_bytes": model.size_bytes, "parameter_size": model.parameter_size,
                      "text": embeds_text(model), "pictures": embeds_images(model), "multimodal": is_multimodal(model),
                      "experimental": is_research(model.name)}
                     for model in models + research if embeds_text(model) or embeds_images(model)]
        generation = s.chat.generation
        chat_model = pick_chat_model(models, settings.chat_model) if ollama["reachable"] else None
        if generation.reference:
            chat_model = generation.reference if generation.public()["has_key"] else None
        embedding_model = pick_embedding_model(models + research, settings.embedding_model)
        with s.db.connect() as conn:
            counts = conn.execute(
                "SELECT COUNT(*) AS total, SUM(status IN ('queued','processing')) AS active FROM documents").fetchone()
        thinking_options = {}
        for model in models:
            if model.can_chat and "thinking" in model.capabilities:
                thinking_options[model.name] = thinking.options(s.ollama.thinking_values(model))
        return {
            "version": __version__,
            "runtime": s.ollama.runtime.status(ollama["reachable"]),
            "generation": generation.public(),
            "vision_provider": s.chat.vision.public(),
            "cloud_search": semantic.cloud.public(),
            "search_failure": semantic.failure,
            "compact_available": bool(importlib.util.find_spec("onnxruntime")) and not generation.local_only,
            "keyword_only": settings.keyword_only,
            "thinking": settings.thinking,
            "memory_enabled": settings.memory_enabled,
            "ollama": ollama,
            "models": [{**model.public(), "thinking_options": thinking_options.get(model.name, [])} for model in models],
            "chat_model": {"name": chat_model, "configured": settings.chat_model},
            "embedding_model": {"name": embedding_model, "configured": settings.embedding_model},
            "recommended": {"chat": RECOMMENDED_CHAT_MODEL, "embedding": RECOMMENDED_EMBEDDING_MODEL},
            "library": {"documents": counts["total"] or 0, "processing": counts["active"] or 0},
            "search_models": searchers,
            "retrieval": retrieval,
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
                await run_in_threadpool(s.ollama.invalidate_metadata)
                if s.embeddings is not None:
                    s.embeddings.forget_digests()
                s.indexer.invalidate_models()
                yield {"type": "done", "name": name}
            except OllamaError as exc:
                yield {"type": "error", "code": exc.code, "message": exc.message}

        return ndjson(events())

    async def runtime_change(request: Request) -> Response:
        action = (await read_json(request)).get("action")
        if action not in ("start", "stop"):
            return error("invalid_action", 400)
        runtime = s.ollama.runtime
        if action == "stop" and (s.chat.answering or s.indexer.busy or await run_in_threadpool(s.studio.jobs.active)):
            return error("runtime_busy", 409, "Wait for active jobs to finish.")
        try:
            await run_in_threadpool(runtime.start if action == "start" else runtime.stop)
        except RuntimeErrorState as exc:
            return error("runtime_unavailable", 409, str(exc))
        except (OSError, subprocess.TimeoutExpired):
            return error("runtime_failed", 503, "Could not change the Ollama process.")
        await run_in_threadpool(s.ollama.invalidate_metadata)
        s.indexer.invalidate_models()
        return Response(status_code=204)

    async def compact_install(request: Request) -> Response:
        name = (await read_json(request)).get("model")
        if s.chat.generation.local_only or name not in tuple(MODELS) or not importlib.util.find_spec("onnxruntime"):
            return error("model_unavailable", 400)
        await run_in_threadpool(s.embeddings.semantic.local[name].install)
        return Response(status_code=204)

    async def generation_put(request: Request) -> Response:
        body = await read_json(request)
        slot = body.get("slot", "generation")
        if slot not in ("generation", "vision", "embedding"):
            return error("provider_invalid", 400, "Unknown provider capability.")
        enabling = body.get("provider") != "Ollama" and body.get("remove_key") is not True
        if slot == "embedding":
            semantic = s.embeddings.semantic
            if enabling and body.get("authorize_indexing") is not True:
                return error("consent_required", 400, "Confirm cloud indexing first.")
            if not semantic.lock.acquire(blocking=False):
                return error("busy", 409, "Wait for the current embedding request to finish.")
            try:
                def select(conn, provider, model):
                    name = None if provider == "Ollama" else f"cloud:{provider}:{model}"
                    conn.execute("DELETE FROM settings WHERE key='cloud.paused'")
                    if name or (s.settings.get_in(conn).embedding_model or "").startswith("cloud:"):
                        s.settings.update_in(conn, {"embedding_model": name, "keyword_only": not name,
                                                    "retrieval_mode": "text"})

                if await run_in_threadpool(semantic.cloud.configure, body, on_selection=select):
                    semantic.failure = None
                    s.embeddings.forget_digests()
                    s.indexer.invalidate_models()
            finally:
                semantic.lock.release()
            return JSONResponse(semantic.cloud.public())
        selected = s.chat.vision if slot == "vision" else s.chat.generation
        if slot == "vision" and enabling and body.get("authorize_regions") is not True:
            return error("consent_required", 400, "Confirm sending selected regions.")
        await run_in_threadpool(selected.configure, body)
        return JSONResponse(selected.public())

    async def generation_models(request: Request) -> Response:
        body = await read_json(request)
        slot = body.get("slot", "generation")
        if slot not in ("generation", "vision", "embedding"):
            return error("provider_invalid", 400, "Unknown provider capability.")
        selected = s.chat.vision if slot == "vision" else s.embeddings.semantic.cloud if slot == "embedding" else s.chat.generation
        return JSONResponse(await selected.discover(body))

    async def settings_get(_request: Request) -> Response:
        return JSONResponse(asdict(await run_in_threadpool(s.settings.get)))

    async def settings_put(request: Request) -> Response:
        body = await read_json(request)

        def commit():
            with s.db.transaction() as conn:
                before = s.settings.get_in(conn)
                if (str(body.get("embedding_model", "")).startswith("cloud:") or
                        (before.keyword_only and body.get("keyword_only") is False
                         and (before.embedding_model or "").startswith("cloud:") and "embedding_model" not in body)):
                    return before, None
                return before, s.settings.update_in(conn, body)

        before, updated = await run_in_threadpool(commit)
        if updated is None:
            return error("consent_required", 400, "Select the embedding provider and confirm cloud indexing.")
        if (updated.chat_model, updated.vision_model, updated.embedding_model) != (
                before.chat_model, before.vision_model, before.embedding_model):
            await run_in_threadpool(s.ollama.invalidate_metadata)
        if (updated.keyword_only, updated.embedding_model, updated.retrieval_mode, updated.visual_model) != (
                before.keyword_only, before.embedding_model, before.retrieval_mode, before.visual_model):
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

    async def document_outline(request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(s.library.outline, request.path_params["document_id"]))

    async def document_cover(request: Request) -> Response:
        image = await run_in_threadpool(s.library.cover, request.path_params["document_id"])
        return Response(image, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400",
                                                                 "Content-Security-Policy": "default-src 'none'; sandbox"})

    async def document_page_text(request: Request) -> Response:
        page = request.path_params["page"]
        if not 1 <= page <= 100000:
            return error("page_not_found", 404)
        return JSONResponse(await run_in_threadpool(s.library.page_text, request.path_params["document_id"], page))

    # -- notebook -------------------------------------------------------
    async def notes_list(request: Request) -> Response:
        params = request.query_params
        notes = await run_in_threadpool(s.notes.list, params.get("document_id"), params.get("kind"), params.get("q"))
        return JSONResponse({"notes": notes})

    def region_query(request: Request) -> tuple[list[float], int, list[list[float]] | None]:
        """``rect=x0,y0,x1,y1`` and optionally ``shape=x,y;x,y;…`` for a freeform outline."""
        try:
            rect = [float(v) for v in request.query_params.get("rect", "").split(",")]
            size = int(request.query_params.get("size", str(DEFAULT_SIDE)))
            raw = request.query_params.get("shape")
            shape = [[float(v) for v in point.split(",")] for point in raw.split(";", 100)] if raw else None
        except ValueError as exc:
            raise LibraryError("region_invalid", 400, "Select an area of the page.") from exc
        shape = clean_shape(shape)
        return clean_region(shape_bounds(shape) if shape else rect), size, shape

    async def page_regions(request: Request) -> Response:
        regions = await run_in_threadpool(s.visuals.regions, request.path_params["document_id"], request.path_params["page"])
        return JSONResponse({"regions": regions})

    async def page_region(request: Request) -> Response:
        rect, size, shape = region_query(request)
        view = await run_in_threadpool(s.visuals.region, request.path_params["document_id"], request.path_params["page"], rect, size,
                                       False, shape)
        return JSONResponse({key: view[key] for key in ("rect", "shape", "image", "width", "height", "text", "caption")})

    async def page_crop(request: Request) -> Response:
        rect, size, shape = region_query(request)
        data = await run_in_threadpool(s.visuals.png, request.path_params["document_id"], request.path_params["page"], rect, size,
                                       shape)
        return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=600",
                                                             "Content-Disposition": "inline"})

    async def note_image(request: Request) -> Response:
        data = await run_in_threadpool(s.notes.image, request.path_params["note_id"])
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})

    async def vision_status(_request: Request) -> Response:
        if s.chat.vision.reference:
            return JSONResponse({"models": [], "model": s.chat.vision.reference, "cloud": True, "chosen": None})
        # What is already known; nothing is loaded or tested by asking.
        settings = await run_in_threadpool(s.settings.get)
        installed = await run_in_threadpool(s.ollama.list_models)
        chat = pick_chat_model(installed, settings.chat_model)
        order = vision_candidates(installed, chat, settings.vision_model)
        by_name = {m.name: m for m in installed}
        version = await run_in_threadpool(s.ollama.version)
        checks = {name: await run_in_threadpool(s.chat.vision_checks.known, by_name[name], version)
                  for name in vision_candidates(installed, chat, None)}
        expected = next((name for name in order if checks.get(name) is not False), None)
        return JSONResponse({"models": [{"name": name, "reads_images": ok} for name, ok in checks.items()],
                             "model": expected, "chosen": settings.vision_model})

    async def vision_recheck(_request: Request) -> Response:
        await run_in_threadpool(s.chat.vision_checks.forget)
        return Response(status_code=204)

    async def notes_create(request: Request) -> Response:
        body = await read_json(request)
        figure = None
        if body.get("kind") == "figure":
            rects = body.get("rects")
            if not valid_document_id(body.get("document_id")) or not isinstance(rects, list) or len(rects) != 1:
                raise LibraryError("region_invalid", 400, "Select one area of the page.")
            view = await run_in_threadpool(lambda: s.visuals.region(body["document_id"], body.get("page"), rects[0], MODEL_SIDE, True,
                                                                    body.get("shape")))
            figure = {"rect": view["rect"], "shape": view["shape"], "caption": view["caption"], "thumbnail": base64.b64decode(view["thumbnail"]),
                      "width": view["thumbnail_size"][0], "height": view["thumbnail_size"][1]}
        return JSONResponse(await run_in_threadpool(s.notes.create, body, figure), status_code=201)

    async def note_patch(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.notes.update, request.path_params["note_id"], body))

    async def note_delete(request: Request) -> Response:
        await run_in_threadpool(s.notes.delete, request.path_params["note_id"])
        return Response(status_code=204)

    async def notes_export(request: Request) -> Response:
        document_id = request.query_params.get("document_id")
        if document_id is not None and not valid_document_id(document_id):
            return error("document_not_found", 404)
        title, text = await run_in_threadpool(s.notes.export_markdown, document_id)
        return _download(text, "text/markdown; charset=utf-8", title, "md")

    # -- memory ---------------------------------------------------------
    async def memory_list(_request: Request) -> Response:
        settings = await run_in_threadpool(s.settings.get)
        return JSONResponse({"enabled": settings.memory_enabled, "items": await run_in_threadpool(s.memory.list)})

    async def memory_add(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.memory.add, body.get("text"), body.get("source")), status_code=201)

    async def memory_clear(_request: Request) -> Response:
        await run_in_threadpool(s.memory.clear)
        return Response(status_code=204)

    async def memory_patch(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.memory.update, request.path_params["memory_id"], body))

    async def memory_delete(request: Request) -> Response:
        await run_in_threadpool(s.memory.delete, request.path_params["memory_id"])
        return Response(status_code=204)

    async def memory_export(_request: Request) -> Response:
        return _download(await run_in_threadpool(s.memory.export_markdown), "text/markdown; charset=utf-8", "MEMORY", "md")

    # -- search ---------------------------------------------------------
    async def search(request: Request) -> Response:
        query = request.query_params.get("q", "")
        scope = request.query_params.get("scope", "all")
        if scope not in {"all", "passages", "documents", "conversations", "notes"}:
            return error("scope_invalid", 400)
        allow = request.headers.get("x-rag-pdf") == "1" and request.query_params.get("preview") != "1"
        return JSONResponse(await run_in_threadpool(s.search.run, query, scope, allow_cloud=allow))

    # -- document tools -------------------------------------------------
    async def overview_get(request: Request) -> Response:
        # No overview yet is a normal state, not an error: {"overview": null}.
        return JSONResponse({"overview": await run_in_threadpool(s.studio.find_overview, request.path_params["document_id"])})

    async def overview_create(request: Request) -> Response:
        return await streamed(s.studio.overview(request.path_params["document_id"]))

    async def decks_list(_request: Request) -> Response:
        return JSONResponse({"decks": await run_in_threadpool(s.studio.decks),
                             "due": await run_in_threadpool(s.studio.due_count)})

    async def study_activity(request: Request) -> Response:
        try:
            offset = int(request.query_params.get("tz", "0"))
        except ValueError:
            offset = 0
        return JSONResponse(await run_in_threadpool(lambda: s.studio.activity(utc_offset_minutes=offset)))

    async def decks_create(request: Request) -> Response:
        body = await read_json(request)
        return await streamed(s.studio.create_deck(body.get("document_ids", []), body.get("note_ids"), body.get("title"),
                                                   body.get("count", 12)))

    async def card_create(request: Request) -> Response:
        body = await read_json(request)
        figure = None
        if body.get("visual"):
            rects = body.get("rects")
            if not valid_document_id(body.get("document_id")) or not isinstance(rects, list) or len(rects) != 1:
                raise LibraryError("region_invalid", 400, "Select one area of the page.")
            view = await run_in_threadpool(lambda: s.visuals.region(body["document_id"], body.get("page"), rects[0], MODEL_SIDE, True,
                                                                    body.get("shape")))
            figure = {"rect": view["rect"], "shape": view["shape"], "caption": view["caption"]}
        return JSONResponse(await run_in_threadpool(s.studio.add_card, body, figure), status_code=201)

    async def deck_get(request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(s.studio.deck, request.path_params["deck_id"]))

    async def deck_patch(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.studio.rename_deck, request.path_params["deck_id"], body.get("title")))

    async def deck_delete(request: Request) -> Response:
        await run_in_threadpool(s.studio.delete_deck, request.path_params["deck_id"])
        return Response(status_code=204)

    async def card_patch(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.studio.edit_card, request.path_params["deck_id"],
                                                    request.path_params["card_id"], body))

    async def card_delete(request: Request) -> Response:
        await run_in_threadpool(s.studio.delete_card, request.path_params["deck_id"], request.path_params["card_id"])
        return Response(status_code=204)

    async def card_review(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.studio.review, request.path_params["deck_id"],
                                                    request.path_params["card_id"], body.get("grade")))

    async def comparisons_list(_request: Request) -> Response:
        return JSONResponse({"comparisons": await run_in_threadpool(s.studio.comparisons)})

    async def comparisons_create(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.studio.create_comparison, body.get("document_ids"), body.get("fields"),
                                                    body.get("title")), status_code=201)

    async def comparison_get(request: Request) -> Response:
        return JSONResponse(await run_in_threadpool(s.studio.comparison, request.path_params["comparison_id"]))

    async def comparison_patch(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.studio.update_comparison, request.path_params["comparison_id"], body))

    async def comparison_cell(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.studio.set_cell, request.path_params["comparison_id"],
                                                    body.get("document_id"), body.get("field"), body.get("value")))

    async def comparison_delete(request: Request) -> Response:
        await s.studio.jobs.cancel(request.path_params["comparison_id"])
        await run_in_threadpool(s.studio.delete_comparison, request.path_params["comparison_id"])
        return Response(status_code=204)

    async def comparison_run(request: Request) -> Response:
        body = await read_json(request)
        only = body.get("cell")
        if only is not None and not (isinstance(only, dict) and valid_document_id(only.get("document_id"))
                                     and isinstance(only.get("field"), str)):
            return error("cell_invalid", 400)
        comparison_id = request.path_params["comparison_id"]
        if body.get("background"):
            job = await s.studio.jobs.start(comparison_id, bool(body.get("refresh")), only, bool(body.get("thorough")),
                                            body.get("replace_edited") is True)
            return JSONResponse(job, status_code=202)
        return await streamed(s.studio.run_comparison(comparison_id, bool(body.get("refresh")), only, bool(body.get("thorough")),
                                                      body.get("replace_edited") is True))

    async def comparison_cancel(request: Request) -> Response:
        comparison_id = request.path_params["comparison_id"]
        await run_in_threadpool(s.studio.comparison, comparison_id)  # 404 for an unknown table
        return JSONResponse({"job": await s.studio.jobs.cancel(comparison_id)})

    async def jobs_list(_request: Request) -> Response:
        return JSONResponse({"jobs": await run_in_threadpool(s.studio.jobs.active)})

    async def comparison_export(request: Request) -> Response:
        kind = request.query_params.get("format", "csv")
        if kind not in {"csv", "md"}:
            return error("format_invalid", 400)
        title, media, text = await run_in_threadpool(s.studio.export_comparison, request.path_params["comparison_id"], kind)
        return _download(text, media, title, kind)

    # -- conversations --------------------------------------------------
    async def conversations_list(request: Request) -> Response:
        document_id = request.query_params.get("document_id")
        if document_id is not None and not valid_document_id(document_id):
            return error("document_not_found", 404)
        return JSONResponse({"conversations": await run_in_threadpool(s.chat.list, document_id)})

    async def conversation_export(request: Request) -> Response:
        title, text = await run_in_threadpool(s.chat.export_markdown, request.path_params["conversation_id"])
        return Response(text, media_type="text/markdown; charset=utf-8", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + _quote(_filename(title) + ".md")})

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

    async def conversation_title(request: Request) -> Response:
        conversation_id = request.path_params["conversation_id"]
        title = await s.chat.retitle(conversation_id)
        if title is None:
            return error("title_unavailable", 422, "There is no answered question to name this conversation from yet.")
        return JSONResponse(await run_in_threadpool(s.chat.get, conversation_id))

    async def conversation_delete(request: Request) -> Response:
        await run_in_threadpool(s.chat.delete, request.path_params["conversation_id"])
        return Response(status_code=204)

    async def conversation_documents(request: Request) -> Response:
        body = await read_json(request)
        return JSONResponse(await run_in_threadpool(s.chat.set_documents, request.path_params["conversation_id"],
                                                    body.get("document_ids")))

    async def _stream_answer(conversation_id: str, question: str, quote: Any = None, choice: Any = None,
                             replace: Any = None) -> Response:
        events = s.chat.answer(conversation_id, question, quote, choice, replace)
        first = await events.__anext__()  # validation errors surface here as JSON, before streaming starts

        async def chained() -> Any:
            yield first
            async for event in events:
                yield event

        return ndjson(chained())

    async def message_create(request: Request) -> Response:
        body = await read_json(request)
        return await _stream_answer(request.path_params["conversation_id"], body.get("content"), body.get("quote"),
                                    body.get("thinking"))

    async def message_retry(request: Request) -> Response:
        conversation_id = request.path_params["conversation_id"]

        plan = await run_in_threadpool(s.chat.plan_retry, conversation_id)
        return await _stream_answer(conversation_id, plan.question, plan.quote, replace=plan)

    async def message_edit(request: Request) -> Response:
        conversation_id = request.path_params["conversation_id"]
        body = await read_json(request)
        content = body.get("content")
        if not isinstance(content, str) or not content.strip():
            return error("question_empty", 400, "Type a question first.")
        plan = await run_in_threadpool(s.chat.plan_edit, conversation_id, request.path_params["message_id"])
        return await _stream_answer(conversation_id, content, plan.quote, replace=plan)

    doc = "/api/documents/{document_id:str}"
    conv = "/api/conversations/{conversation_id:str}"
    table = [
        ("/api/health", health, ["GET"]),
        ("/api/status", status, ["GET"]),
        ("/api/models/pull", pull_model, ["POST"]),
        ("/api/runtime", runtime_change, ["POST"]),
        ("/api/generation/compact", compact_install, ["POST"]),
        ("/api/generation", generation_put, ["PUT"]),
        ("/api/generation/models", generation_models, ["POST"]),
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
        (doc + "/outline", document_outline, ["GET"]),
        (doc + "/cover", document_cover, ["GET"]),
        ("/api/conversations", conversations_list, ["GET"]),
        ("/api/conversations", conversations_create, ["POST"]),
        (conv, conversation_get, ["GET"]),
        (conv, conversation_patch, ["PATCH"]),
        (conv, conversation_delete, ["DELETE"]),
        (conv + "/documents", conversation_documents, ["PUT"]),
        (conv + "/title", conversation_title, ["POST"]),
        (conv + "/messages", message_create, ["POST"]),
        (conv + "/retry", message_retry, ["POST"]),
        (conv + "/messages/{message_id:str}/edit", message_edit, ["POST"]),
        (conv + "/export", conversation_export, ["GET"]),
        ("/api/notes", notes_list, ["GET"]),
        ("/api/notes", notes_create, ["POST"]),
        ("/api/notes/export", notes_export, ["GET"]),
        ("/api/notes/{note_id:str}", note_patch, ["PATCH"]),
        ("/api/notes/{note_id:str}", note_delete, ["DELETE"]),
        ("/api/notes/{note_id:str}/image", note_image, ["GET"]),
        (doc + "/pages/{page:int}/regions", page_regions, ["GET"]),
        (doc + "/pages/{page:int}/region", page_region, ["GET"]),
        (doc + "/pages/{page:int}/crop", page_crop, ["GET"]),
        ("/api/vision", vision_status, ["GET"]),
        ("/api/vision/recheck", vision_recheck, ["POST"]),
        ("/api/search", search, ["GET"]),
        ("/api/memory", memory_list, ["GET"]),
        ("/api/memory", memory_add, ["POST"]),
        ("/api/memory", memory_clear, ["DELETE"]),
        ("/api/memory/export", memory_export, ["GET"]),
        ("/api/memory/{memory_id:str}", memory_patch, ["PATCH"]),
        ("/api/memory/{memory_id:str}", memory_delete, ["DELETE"]),
        (doc + "/overview", overview_get, ["GET"]),
        (doc + "/overview", overview_create, ["POST"]),
        ("/api/decks", decks_list, ["GET"]),
        ("/api/study/activity", study_activity, ["GET"]),
        ("/api/decks", decks_create, ["POST"]),
        ("/api/cards", card_create, ["POST"]),
        ("/api/decks/{deck_id:str}", deck_get, ["GET"]),
        ("/api/decks/{deck_id:str}", deck_patch, ["PATCH"]),
        ("/api/decks/{deck_id:str}", deck_delete, ["DELETE"]),
        ("/api/decks/{deck_id:str}/cards/{card_id:str}", card_patch, ["PATCH"]),
        ("/api/decks/{deck_id:str}/cards/{card_id:str}", card_delete, ["DELETE"]),
        ("/api/decks/{deck_id:str}/cards/{card_id:str}/review", card_review, ["POST"]),
        ("/api/comparisons", comparisons_list, ["GET"]),
        ("/api/comparisons", comparisons_create, ["POST"]),
        ("/api/comparisons/{comparison_id:str}", comparison_get, ["GET"]),
        ("/api/comparisons/{comparison_id:str}", comparison_patch, ["PATCH"]),
        ("/api/comparisons/{comparison_id:str}", comparison_delete, ["DELETE"]),
        ("/api/comparisons/{comparison_id:str}/run", comparison_run, ["POST"]),
        ("/api/comparisons/{comparison_id:str}/cancel", comparison_cancel, ["POST"]),
        ("/api/jobs", jobs_list, ["GET"]),
        ("/api/comparisons/{comparison_id:str}/cells", comparison_cell, ["PUT"]),
        ("/api/comparisons/{comparison_id:str}/export", comparison_export, ["GET"]),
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


def _download(text: str, media: str, title: str, extension: str) -> Response:
    return Response(text, media_type=media, headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + _quote(f"{_filename(title)}.{extension}")})


def _filename(title: str) -> str:
    clean = "".join(c if c.isalnum() or c in " -_" else " " for c in title)
    return "-".join(clean.split())[:80] or "export"


def _quote(name: str) -> str:
    from urllib.parse import quote

    return quote(name, safe="")
