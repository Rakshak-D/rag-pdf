"""Conversations: one chat that can be general or grounded in attached documents.

A conversation's attached documents decide how each question is answered:

* no documents attached: a general answer, labelled as not from documents;
* documents attached: passages are retrieved from those documents only, the
  model is told to answer from them with numbered citations and to say when
  they do not contain the answer. If none of the attached documents can be
  searched yet, no ungrounded answer is substituted.

Answers stream to the client. If the client stops or disconnects, generation
is cancelled and the partial answer is kept, marked as stopped.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import logging
import re
import secrets
from typing import Any

from starlette.concurrency import run_in_threadpool

from .db import Database, dumps, loads, now
from .library import public_document, valid_document_id
from .ollama import OllamaClient, OllamaError
from .retrieval import Hit, Retriever
from .settings import Settings, SettingsStore, pick_chat_model, pick_embedding_model


log = logging.getLogger("rag_pdf.chat")


MAX_QUESTION_CHARS = 8000
MAX_HISTORY_MESSAGES = 8
MAX_ATTACHED_DOCUMENTS = 20
_ID = re.compile(r"^[0-9a-f]{20}$")
_CITATION_GROUP = re.compile(r"[\[【]\s*(\d{1,2}(?:\s*(?:,|;|–|-|and)\s*\d{1,2})*)\s*[\]】]")

GENERAL_SYSTEM = (
    "You are RAG-PDF, a helpful assistant running locally on the user's computer. "
    "No documents are attached to this conversation, so answer from general knowledge and say so if you are unsure. "
    "Do not claim to have read any document and do not invent citations. "
    "If the user asks about a specific document, tell them they can attach a PDF to the conversation."
)

# Wording chosen by measurement with gemma4:e2b (docs/product/OVERHAUL-REPORT.md, "Answer faithfulness"):
# inviting the model to "draw conclusions" made it attribute a fact to the wrong rock sample in 3 of 4
# runs; this wording was faithful in 5 of 5 runs and cited both documents in each comparison tried.
GROUNDED_SYSTEM = (
    "You are RAG-PDF, a careful assistant that answers questions about the user's documents. "
    "Answer using only the numbered excerpts provided with the question. "
    "When asked to compare or summarize, state what the excerpts say about each item, citing each. "
    "After every sentence that uses an excerpt, cite it with its number in square brackets, for example [2]; "
    "cite several like [1][3]. "
    "If the excerpts do not contain the answer, say plainly that the attached documents do not cover it, "
    "and do not answer from outside knowledge. "
    "When documents disagree, say so and cite each. Be concise and well organized; use short paragraphs or lists."
)


class ChatError(RuntimeError):
    def __init__(self, code: str, status: int = 400, message: str = "") -> None:
        self.code = code
        self.status = status
        self.message = message
        super().__init__(code)


def valid_conversation_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def normalize_citations(text: str, count: int) -> tuple[str, list[int]]:
    """Rewrite citation groups to ``[n]`` markers and return the valid numbers cited."""
    cited: list[int] = []

    def replace(match: re.Match[str]) -> str:
        numbers: list[int] = []
        for part in re.split(r"\s*(?:,|;|and)\s*", match.group(1)):
            span = re.split(r"\s*[–-]\s*", part)
            if len(span) == 2 and span[0].isdigit() and span[1].isdigit() and 0 < int(span[1]) - int(span[0]) <= 8:
                numbers.extend(range(int(span[0]), int(span[1]) + 1))
            elif part.strip().isdigit():
                numbers.append(int(part))
        valid = [n for n in numbers if 1 <= n <= count]
        for n in valid:
            if n not in cited:
                cited.append(n)
        return "".join(f"[{n}]" for n in valid) if valid else ""

    normalized = _CITATION_GROUP.sub(replace, text)
    # Small models echo the excerpt labels at the start of a line ("[1] The rock..."). A citation
    # follows the claim it supports, so markers that open a line or list item are dropped.
    stripped = _LEADING_MARKERS.sub(r"\1", normalized)
    if not stripped.strip():
        return normalized, cited
    remaining = {int(n) for n in re.findall(r"\[(\d{1,2})\]", stripped)}
    return stripped, [n for n in cited if n in remaining]


_LEADING_MARKERS = re.compile(r"(?m)^([ \t]*(?:[-*•]|\d{1,2}[.)])?[ \t]*)(?:\[\d{1,2}\][ \t]*)+")
_ABSTENTION = re.compile(
    r"\b(?:do(?:es)?\s+not|don't|doesn't)\s+(?:cover|contain|mention|include|provide|say|discuss|describe|address)"
    r"|\bno\s+information\b|\bnot\s+(?:covered|mentioned|described|discussed)\b",
    re.IGNORECASE,
)


def is_abstention(text: str) -> bool:
    """A short answer that only says the documents do not cover the question."""
    return len(text) <= 400 and bool(_ABSTENTION.search(text))


def _title_from(question: str) -> str:
    words = " ".join(question.split())
    if len(words) <= 60:
        return words
    cut = words[:60].rsplit(" ", 1)[0]
    return f"{cut}…"


def _public_message(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "role": row["role"],
        "content": row["content"],
        "status": row["status"],
        "mode": row["mode"],
        "model": row["model"],
        "sources": loads(row["sources"], []),
        "scope": loads(row["scope"], []),
        "notices": loads(row["notices"], []),
        "error_code": row["error_code"],
        "created_at": row["created_at"],
    }


def _source_payload(number: int, hit: Hit) -> dict[str, Any]:
    return {
        "n": number,
        "document_id": hit.document_id,
        "document_title": hit.document_title,
        "page": hit.page,
        "text": hit.text,
        "rects": hit.rects,
        "cited": False,
    }


class ChatService:
    def __init__(self, db: Database, ollama: OllamaClient, retriever: Retriever, settings: SettingsStore,
                 max_concurrent: int = 2, answer_timeout: float = 600) -> None:
        self._db = db
        self._answer_timeout = answer_timeout
        self._active: dict[asyncio.Task[None], Any] = {}
        self._closing = False
        self._loop: asyncio.AbstractEventLoop | None = None
        # No answer can still be streaming when the server starts: keep the
        # partial text of answers interrupted by a crash or forced shutdown.
        with self._db.transaction() as conn:
            conn.execute("UPDATE messages SET status = 'stopped' WHERE status = 'streaming'")
        self._ollama = ollama
        self._retriever = retriever
        self._settings = settings
        self._slots = asyncio.Semaphore(max_concurrent)

    def request_shutdown(self) -> None:
        """Stop every answer being written (server shutdown). Safe from a signal handler."""
        self._closing = True
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._interrupt_all)

    def _interrupt_all(self) -> None:
        for interrupt in list(self._active.values()):
            interrupt("shutdown")

    # -- conversations -------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT c.id, c.title, c.created_at, c.updated_at, "
                "(SELECT COUNT(*) FROM conversation_documents d WHERE d.conversation_id = c.id) AS document_count, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count "
                "FROM conversations c ORDER BY c.updated_at DESC LIMIT 500"
            ).fetchall()
        return [dict(row) for row in rows]

    def create(self, document_ids: list[str] | None = None, title: str | None = None) -> dict[str, Any]:
        conversation_id = secrets.token_hex(10)
        stamp = now()
        clean_title = " ".join((title or "").split())[:120] or "New conversation"
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO conversations(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                         (conversation_id, clean_title, stamp, stamp))
        if document_ids:
            self.set_documents(conversation_id, document_ids)
        return self.get(conversation_id)

    def _require(self, conversation_id: str) -> Any:
        if not valid_conversation_id(conversation_id):
            raise ChatError("conversation_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if row is None:
            raise ChatError("conversation_not_found", 404)
        return row

    def documents(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT d.* FROM conversation_documents cd JOIN documents d ON d.id = cd.document_id "
                "WHERE cd.conversation_id = ? ORDER BY cd.added_at", (conversation_id,)
            ).fetchall()
        return [public_document(row) for row in rows]

    def get(self, conversation_id: str) -> dict[str, Any]:
        row = self._require(conversation_id)
        with self._db.connect() as conn:
            messages = conn.execute("SELECT * FROM messages WHERE conversation_id = ? ORDER BY seq", (conversation_id,)).fetchall()
        return {
            "id": row["id"], "title": row["title"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "documents": self.documents(conversation_id),
            "messages": [_public_message(message) for message in messages],
        }

    def rename(self, conversation_id: str, title: object) -> dict[str, Any]:
        self._require(conversation_id)
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
            raise ChatError("title_invalid", 400, "Use a title of 1 to 120 characters.")
        with self._db.transaction() as conn:
            conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (" ".join(title.split()), conversation_id))
        return self.get(conversation_id)

    def delete(self, conversation_id: str) -> None:
        self._require(conversation_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    def set_documents(self, conversation_id: str, document_ids: object) -> dict[str, Any]:
        self._require(conversation_id)
        if not isinstance(document_ids, list) or len(document_ids) > MAX_ATTACHED_DOCUMENTS \
                or not all(valid_document_id(value) for value in document_ids):
            raise ChatError("documents_invalid", 400, f"Attach up to {MAX_ATTACHED_DOCUMENTS} documents.")
        unique = list(dict.fromkeys(document_ids))
        with self._db.transaction() as conn:
            if unique:
                placeholders = ",".join("?" for _ in unique)
                found = {row["id"] for row in conn.execute(f"SELECT id FROM documents WHERE id IN ({placeholders})", unique)}
                if len(found) != len(unique):
                    raise ChatError("document_not_found", 404, "One of the documents is no longer in the library.")
            existing = {row["document_id"]: row["added_at"] for row in conn.execute(
                "SELECT document_id, added_at FROM conversation_documents WHERE conversation_id = ?", (conversation_id,))}
            conn.execute("DELETE FROM conversation_documents WHERE conversation_id = ?", (conversation_id,))
            stamp = now()
            conn.executemany(
                "INSERT INTO conversation_documents(conversation_id, document_id, added_at) VALUES (?, ?, ?)",
                [(conversation_id, document_id, existing.get(document_id, stamp + index * 1e-6)) for index, document_id in enumerate(unique)],
            )
        return self.get(conversation_id)

    # -- answering -----------------------------------------------------
    def _history(self, conversation_id: str, before_seq: int) -> list[dict[str, str]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT role, content FROM messages WHERE conversation_id = ? AND seq < ? AND status IN ('complete', 'stopped') "
                "AND content != '' ORDER BY seq DESC LIMIT ?", (conversation_id, before_seq, MAX_HISTORY_MESSAGES)
            ).fetchall()
        history = [{"role": row["role"], "content": row["content"][:2000]} for row in reversed(rows)]
        while history and history[0]["role"] != "user":
            history.pop(0)
        return history

    def _insert_message(self, conn: Any, conversation_id: str, role: str, content: str, status: str, **fields: Any) -> str:
        message_id = secrets.token_hex(10)
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE conversation_id = ?", (conversation_id,)).fetchone()[0]
        conn.execute(
            "INSERT INTO messages(id, conversation_id, seq, role, content, status, mode, model, sources, scope, notices, error_code, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (message_id, conversation_id, seq, role, content, status, fields.get("mode"), fields.get("model"),
             dumps(fields.get("sources", [])), dumps(fields.get("scope", [])), dumps(fields.get("notices", [])),
             fields.get("error_code"), now()),
        )
        return message_id

    def _finish(self, message_id: str, conversation_id: str, **fields: Any) -> dict[str, Any]:
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = [dumps(value) if name in {"sources", "notices", "scope"} else value for name, value in fields.items()]
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE messages SET {assignments} WHERE id = ?", (*values, message_id))
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conversation_id))
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if row is None:
            # The conversation was deleted while this answer was being written.
            return {"id": message_id, "role": "assistant", "content": fields.get("content", ""), "status": fields.get("status", "stopped"),
                    "mode": fields.get("mode"), "model": fields.get("model"), "sources": [], "scope": [], "notices": [],
                    "error_code": fields.get("error_code"), "created_at": now()}
        return _public_message(row)

    def prepare_retry(self, conversation_id: str) -> str:
        """Remove the last answer so the last question can be asked again; returns that question."""
        self._require(conversation_id)
        with self._db.transaction() as conn:
            rows = conn.execute("SELECT id, role, content, seq FROM messages WHERE conversation_id = ? ORDER BY seq DESC LIMIT 2",
                                (conversation_id,)).fetchall()
            if not rows:
                raise ChatError("nothing_to_retry", 409)
            if rows[0]["role"] == "assistant":
                if len(rows) < 2 or rows[1]["role"] != "user":
                    raise ChatError("nothing_to_retry", 409)
                conn.execute("DELETE FROM messages WHERE id IN (?, ?)", (rows[0]["id"], rows[1]["id"]))
                return rows[1]["content"]
            conn.execute("DELETE FROM messages WHERE id = ?", (rows[0]["id"],))
            return rows[0]["content"]

    async def answer(self, conversation_id: str, question: object) -> AsyncIterator[dict[str, Any]]:
        conversation = await run_in_threadpool(self._require, conversation_id)
        if not isinstance(question, str) or not question.strip():
            raise ChatError("question_empty", 400, "Type a question first.")
        question = question.strip()
        if len(question) > MAX_QUESTION_CHARS or any(ord(c) < 32 and c not in "\n\r\t" for c in question):
            raise ChatError("question_invalid", 400, f"Questions can be up to {MAX_QUESTION_CHARS} characters.")
        settings = await run_in_threadpool(self._settings.get)
        documents = await run_in_threadpool(self.documents, conversation_id)

        def record_question() -> tuple[str, str, int]:
            with self._db.transaction() as conn:
                user_id = self._insert_message(conn, conversation_id, "user", question, "complete",
                                               scope=[doc["id"] for doc in documents])
                seq = conn.execute("SELECT seq FROM messages WHERE id = ?", (user_id,)).fetchone()[0]
                assistant_id = self._insert_message(conn, conversation_id, "assistant", "", "streaming",
                                                    mode="documents" if documents else "general",
                                                    scope=[doc["id"] for doc in documents])
                if conversation["title"] == "New conversation":
                    conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (_title_from(question), conversation_id))
                conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conversation_id))
            return user_id, assistant_id, seq

        user_id, assistant_id, seq = await run_in_threadpool(record_question)
        yield {"type": "accepted", "user_message_id": user_id, "message_id": assistant_id}
        async for event in self._respond(conversation_id, assistant_id, seq, question, documents, settings):
            yield event

    async def _respond(self, conversation_id: str, assistant_id: str, seq: int, question: str,
                       documents: list[dict[str, Any]], settings: Settings) -> AsyncIterator[dict[str, Any]]:
        mode = "documents" if documents else "general"
        notices: list[dict[str, Any]] = []
        sources: list[dict[str, Any]] = []
        content = ""
        finished = False
        model: str | None = None
        try:
            try:
                installed = await run_in_threadpool(self._ollama.list_models)
            except OllamaError as exc:
                yield self._failure(assistant_id, conversation_id, exc.code, exc.message, notices, sources)
                finished = True
                return
            model = pick_chat_model(installed, settings.chat_model)
            if model is None:
                code = "chat_model_missing" if settings.chat_model else "no_chat_model"
                message = (f"The selected model {settings.chat_model} is not installed. Choose another in Settings."
                           if settings.chat_model else "No chat model is installed in Ollama. Install one from Settings.")
                yield self._failure(assistant_id, conversation_id, code, message, notices, sources)
                finished = True
                return

            history = await run_in_threadpool(self._history, conversation_id, seq)
            if mode == "documents":
                embedder = pick_embedding_model(installed, settings.embedding_model)
                searchable = [doc for doc in documents if doc["status"] == "ready" and doc["chunk_count"] > 0
                              and embedder is not None and doc["embedding_model"] == embedder]
                for doc in documents:
                    if doc in searchable:
                        continue
                    if doc["status"] in {"queued", "processing"} or (doc["status"] == "ready" and doc["chunk_count"] > 0):
                        reason = "processing"
                    elif doc["status"] == "ready":
                        reason = "no_text"
                    else:
                        reason = "unavailable"
                    notices.append({"code": f"document_{reason}", "document_id": doc["id"], "document_title": doc["title"]})
                if not searchable:
                    finished = True
                    content = _not_searchable_message(documents, notices)
                    message = await run_in_threadpool(lambda: self._finish(
                        assistant_id, conversation_id, content=content, status="complete", mode=mode, model=None,
                        sources=[], notices=notices + [{"code": "no_searchable_documents"}]))
                    yield {"type": "done", "message": message}
                    return
                queries = [question]
                previous = next((turn["content"] for turn in reversed(history) if turn["role"] == "user"), None)
                if previous and len(question.split()) <= 14:
                    queries.append(f"{previous}\n{question}")
                try:
                    hits = await run_in_threadpool(self._retriever.search, queries, searchable, embedder,
                                                   settings.sources_per_answer)
                except OllamaError as exc:
                    yield self._failure(assistant_id, conversation_id, exc.code, exc.message, notices, sources, mode, model)
                    finished = True
                    return
                hits = _fit_budget(hits, settings, history)
                sources = [_source_payload(index + 1, hit) for index, hit in enumerate(hits)]
                messages = [{"role": "system", "content": GROUNDED_SYSTEM}, *history,
                            {"role": "user", "content": _grounded_prompt(question, searchable, hits)}]
            else:
                messages = [{"role": "system", "content": GENERAL_SYSTEM}, *history, {"role": "user", "content": question}]

            yield {"type": "start", "message_id": assistant_id, "mode": mode, "model": model, "sources": sources,
                   "notices": notices}
            capabilities = next((m.capabilities for m in installed if m.name == model), ())
            options = {"temperature": settings.temperature if mode == "general" else min(settings.temperature, 0.3),
                       "num_ctx": settings.context_window, "num_predict": settings.max_answer_tokens}
            think = False if "thinking" in capabilities else None
            try:
                await asyncio.wait_for(self._slots.acquire(), timeout=180)
            except asyncio.TimeoutError:
                yield self._failure(assistant_id, conversation_id, "busy", "Another answer is still being written. Try again shortly.",
                                    notices, sources, mode, model)
                finished = True
                return
            # The model stream runs in its own task and hands events over a queue.
            # Stopping (browser gone), the total deadline (model load, prompt and
            # every token) and server shutdown all cancel that task, which closes
            # the HTTP stream and makes Ollama stop generating. Nothing here
            # awaits during cancellation, so the slot is always released.
            loop = asyncio.get_running_loop()
            self._loop = loop
            queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

            async def produce() -> None:
                try:
                    async for item in self._ollama.chat_stream(model, messages, options=options,
                                                               keep_alive=settings.keep_alive, think=think):
                        queue.put_nowait(("event", item))
                    queue.put_nowait(("end", None))
                except asyncio.CancelledError:
                    queue.put_nowait(("cancelled", None))
                    raise
                except OllamaError as exc:
                    queue.put_nowait(("error", exc))
                except Exception:  # noqa: BLE001 - reported to the user without internal detail
                    log.exception("model stream failed")
                    queue.put_nowait(("error", OllamaError("model_error", "The model failed while answering.")))

            producer = loop.create_task(produce())
            reason: list[str] = []

            def interrupt(why: str) -> None:
                if not reason:
                    reason.append(why)
                producer.cancel()

            timer = loop.call_later(self._answer_timeout, interrupt, "timeout")
            self._active[producer] = interrupt
            if self._closing:
                interrupt("shutdown")
            shut_down = False
            try:
                while True:
                    kind, value = await queue.get()
                    if kind == "event":
                        if "content" in value:
                            content += value["content"]
                            yield {"type": "delta", "text": value["content"]}
                        elif value.get("done") and value.get("done_reason") == "length":
                            notices.append({"code": "answer_truncated"})
                    elif kind == "end":
                        break
                    elif kind == "error":
                        raise value
                    elif reason and reason[0] == "timeout":
                        minutes = max(1, round(self._answer_timeout / 60))
                        raise OllamaError("answer_timeout", f"The answer took longer than {minutes} minute"
                                          f"{'s' if minutes != 1 else ''} and was stopped.")
                    else:
                        shut_down = True
                        break
            finally:
                timer.cancel()
                self._active.pop(producer, None)
                if not producer.done():
                    producer.cancel()
                self._slots.release()
            if shut_down:
                return  # saved as "stopped" with its partial text by the outer finally

            final, cited = normalize_citations(content.strip(), len(sources))
            for source in sources:
                source["cited"] = source["n"] in cited
            if mode == "documents" and sources and not cited:
                # An honest "not covered" answer has nothing to cite; anything else uncited is flagged.
                notices.append({"code": "not_covered" if is_abstention(final) else "no_citations"})
            if not final:
                yield self._failure(assistant_id, conversation_id, "empty_answer", "The model returned an empty answer.",
                                    notices, sources, mode, model)
                finished = True
                return
            message = await run_in_threadpool(lambda: self._finish(
                assistant_id, conversation_id, content=final, status="complete", mode=mode, model=model,
                sources=sources, notices=notices, error_code=None))
            finished = True
            yield {"type": "done", "message": message}
        except OllamaError as exc:
            finished = True
            yield self._failure(assistant_id, conversation_id, exc.code, exc.message, notices, sources, mode, model, content)
        finally:
            if not finished:
                # Stopped by the user, the browser went away, or the server is shutting down.
                partial, cited = normalize_citations(content.strip(), len(sources))
                for source in sources:
                    source["cited"] = source["n"] in cited
                self._finish(assistant_id, conversation_id, content=partial, status="stopped", mode=mode, model=model,
                             sources=sources, notices=notices)

    def _failure(self, assistant_id: str, conversation_id: str, code: str, message: str, notices: list[dict[str, Any]],
                 sources: list[dict[str, Any]], mode: str | None = None, model: str | None = None,
                 content: str = "") -> dict[str, Any]:
        stored = self._finish(assistant_id, conversation_id, content=content.strip(), status="failed", error_code=code,
                              notices=notices + [{"code": "error", "message": message}], sources=sources,
                              **({"mode": mode} if mode else {}), **({"model": model} if model else {}))
        return {"type": "error", "code": code, "message": message, "message_record": stored}


def _not_searchable_message(documents: list[dict[str, Any]], notices: list[dict[str, Any]]) -> str:
    processing = [n["document_title"] for n in notices if n["code"] == "document_processing"]
    no_text = [n["document_title"] for n in notices if n["code"] == "document_no_text"]
    parts = []
    if processing:
        parts.append("Still preparing for search: " + ", ".join(processing) + ".")
    if no_text:
        parts.append("No searchable text (possibly scanned): " + ", ".join(no_text) + ".")
    unavailable = [n["document_title"] for n in notices if n["code"] == "document_unavailable"]
    if unavailable:
        parts.append("Could not be read: " + ", ".join(unavailable) + ".")
    body = " ".join(parts) or "The attached documents cannot be searched yet."
    return ("I can't answer from the attached documents yet. " + body +
            " Ask again when they are ready, or remove them from the conversation for a general answer.")


def _fit_budget(hits: list[Hit], settings: Settings, history: list[dict[str, str]]) -> list[Hit]:
    """Keep the top passages that fit the model's context window."""
    history_chars = sum(len(turn["content"]) for turn in history)
    budget_tokens = settings.context_window - settings.max_answer_tokens - 700 - history_chars // 3
    budget_chars = max(1200, int(budget_tokens * 3.2))
    kept: list[Hit] = []
    used = 0
    for hit in hits:
        cost = len(hit.text) + 80
        if kept and used + cost > budget_chars:
            break
        kept.append(hit)
        used += cost
    return kept


def _grounded_prompt(question: str, documents: list[dict[str, Any]], hits: list[Hit]) -> str:
    names = "; ".join(f"“{doc['title']}”" for doc in documents)
    lines = [f"Attached documents: {names}", "", "Excerpts:"]
    for index, hit in enumerate(hits, start=1):
        lines.append(f"[{index}] “{hit.document_title}”, page {hit.page}:")
        lines.append(hit.text)
        lines.append("")
    if not hits:
        lines.append("(No excerpts matched this question.)")
        lines.append("")
    lines.append(f"Question: {question}")
    return "\n".join(lines)
