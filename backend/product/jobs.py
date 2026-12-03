"""Filling comparison tables, independently of any browser request.

A table is filled by a job that belongs to the application: leaving the page, closing the tab or
dropping a connection does not stop it. Only **Cancel**, deleting the table or closing the
application does. Jobs run one at a time, in the order asked for, so filling several tables never
runs more than one comparison model call at once. Chat keeps its own slot.

Every finished cell is stored as it completes, together with what is still to do. A job that was
queued or running is marked **interrupted** during shutdown or at the next start after a crash; it is
never shown as having carried on, and resuming it does only what is left.

Every change to the queue is one transaction that reads and writes it, so two requests, or a request
and the worker, can never overwrite each other's change. A queued cell is
``[document_id, field, thorough, revision, ticket]``: ``revision`` is the stored cell as it was when
the work was accepted, and a result is stored only if the cell is still that (an edit made since wins);
``ticket`` names one accepted request, so a result is never taken for a later request of the same cell.

States: ``queued`` -> ``running`` -> ``completed`` | ``failed`` | ``cancelled`` | ``interrupted``.
A completed job may contain failed cells; they are retried by asking for the table again.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import logging
import secrets
from typing import TYPE_CHECKING, Any

from starlette.concurrency import run_in_threadpool

from .db import Database, dumps, loads, now
from .library import LibraryError
from .ollama import OllamaError

if TYPE_CHECKING:
    from .studio import Studio


log = logging.getLogger("rag_pdf.jobs")
ACTIVE = ("queued", "running")


def _public(row: Any) -> dict[str, Any]:
    todo = loads(row["todo"], [])
    return {
        "comparison_id": row["comparison_id"], "status": row["status"], "total": row["total"], "done": row["done"],
        "remaining": [{"document_id": item[0], "field": item[1]} for item in todo],
        "current": {"document_id": row["document_id"], "field": row["field"]} if row["field"] else None,
        "error": {"code": row["error_code"], "message": row["error_message"]} if row["error_code"] else None,
        "updated_at": row["updated_at"],
    }


class ComparisonJobs:
    def __init__(self, db: Database, studio: "Studio") -> None:
        self._db = db
        self._studio = studio
        self._order: list[str] = []
        self._watchers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}
        self._worker: asyncio.Task[None] | None = None
        self._running: tuple[str, asyncio.Task[None]] | None = None
        self._closing = False
        self._loop: asyncio.AbstractEventLoop | None = None
        # Nothing ran while the application was closed.
        with self._db.transaction() as conn:
            conn.execute("UPDATE comparison_jobs SET status = 'interrupted', field = NULL, document_id = NULL, updated_at = ? "
                         "WHERE status IN ('queued', 'running')", (now(),))

    # -- state ------------------------------------------------------------
    def get(self, comparison_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM comparison_jobs WHERE comparison_id = ?", (comparison_id,)).fetchone()
        return _public(row) if row else None

    def active(self) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT j.*, c.title AS title FROM comparison_jobs j JOIN comparisons c ON c.id = j.comparison_id "
                                "WHERE j.status IN ('queued', 'running') ORDER BY j.created_at").fetchall()
        return [{**_public(row), "title": row["title"]} for row in rows]

    # -- the queue ------------------------------------------------------------
    def _enqueue(self, comparison_id: str, wanted: list[list[Any]], refresh: bool, single: bool) -> bool:
        """Add the wanted cells, in one transaction. True if this made a new job that needs a worker."""
        stamp = now()
        with self._db.transaction() as conn:
            row = conn.execute("SELECT status, total, todo FROM comparison_jobs WHERE comparison_id = ?",
                               (comparison_id,)).fetchone()
            if row is not None and row["status"] in ACTIVE:
                if refresh and not single:
                    raise LibraryError("job_active", 409, "This table is being filled. Cancel it before filling it again.")
                todo, total = loads(row["todo"], []), row["total"]
                for item in wanted:
                    at = next((index for index, other in enumerate(todo) if other[:2] == item[:2]), None)
                    if at is None:
                        todo.append(item)
                        total += 1
                    elif single:
                        # Asking for a queued cell again changes it only if there is something new to do: a
                        # wider search, or an edit since it was queued that the reader now asks to replace.
                        thorough = max(item[2], todo[at][2])
                        if thorough != todo[at][2] or item[3] != todo[at][3]:
                            todo[at] = [item[0], item[1], thorough, item[3], item[4]]
                conn.execute("UPDATE comparison_jobs SET todo = ?, total = ?, updated_at = ? WHERE comparison_id = ?",
                             (dumps(todo), total, stamp, comparison_id))
                return False
            conn.execute(
                "INSERT INTO comparison_jobs(comparison_id, status, total, done, todo, thorough, created_at, updated_at) "
                "VALUES (?, 'queued', ?, 0, ?, 0, ?, ?) ON CONFLICT(comparison_id) DO UPDATE SET status = 'queued', total = excluded.total, "
                "done = 0, todo = excluded.todo, field = NULL, document_id = NULL, error_code = NULL, "
                "error_message = NULL, created_at = excluded.created_at, updated_at = excluded.updated_at",
                (comparison_id, len(wanted), dumps(wanted), stamp, stamp))
            return True

    def _take(self, comparison_id: str) -> list[Any] | None:
        """The next cell to read, marked as being read. None once the job has ended: an empty queue
        completes it in the same transaction, so nothing can be added in between and then forgotten."""
        with self._db.transaction() as conn:
            row = conn.execute("SELECT status, todo FROM comparison_jobs WHERE comparison_id = ?", (comparison_id,)).fetchone()
            if row is None or row["status"] != "running":
                return None
            todo = loads(row["todo"], [])
            if not todo:
                conn.execute("UPDATE comparison_jobs SET status = 'completed', field = NULL, document_id = NULL, updated_at = ? "
                             "WHERE comparison_id = ?", (now(), comparison_id))
                return None
            conn.execute("UPDATE comparison_jobs SET document_id = ?, field = ?, updated_at = ? WHERE comparison_id = ?",
                         (todo[0][0], todo[0][1], now(), comparison_id))
            return todo[0]

    def _settle(self, comparison_id: str, item: list[Any], cell: dict[str, Any] | None) -> dict[str, Any] | None:
        """Store a result and take its request off the queue, together or not at all.

        Nothing happens if the job has stopped, or the request was replaced by a newer one. A cell that
        changed since the request was accepted keeps what it holds. Returns the progress to report."""
        with self._db.transaction() as conn:
            row = conn.execute("SELECT status, total, done, todo FROM comparison_jobs WHERE comparison_id = ?",
                               (comparison_id,)).fetchone()
            if row is None or row["status"] != "running":
                return None
            todo = loads(row["todo"], [])
            left = [other for other in todo if other[4] != item[4]]
            if len(left) == len(todo):
                return None
            outcome: dict[str, Any] = {"index": row["done"] + 1, "total": row["total"], "cell": None, "kept_edit": False}
            current = self._studio.stored_cell(conn, comparison_id, item[0], item[1])
            if self._studio.revision(current) != item[3]:
                outcome.update(cell=self._studio.public_cell(current) if current is not None else None, kept_edit=True)
            elif cell is not None:
                self._studio.write_cell(conn, comparison_id, cell)
                outcome["cell"] = cell
            conn.execute("UPDATE comparison_jobs SET done = ?, todo = ?, updated_at = ? WHERE comparison_id = ?",
                         (outcome["index"], dumps(left), now(), comparison_id))
            return outcome

    def _changed_since_queued(self, comparison_id: str, item: list[Any]) -> bool:
        with self._db.connect() as conn:
            return self._studio.revision(self._studio.stored_cell(conn, comparison_id, item[0], item[1])) != item[3]

    def _end(self, comparison_id: str, status: str, from_states: tuple[str, ...] = ACTIVE,
             error: tuple[str, str] | None = None) -> bool:
        """Move a job to a final state, only from the states given: a cancelled job stays cancelled."""
        code, message = error or (None, None)
        with self._db.transaction() as conn:
            return conn.execute(
                "UPDATE comparison_jobs SET status = ?, field = NULL, document_id = NULL, error_code = ?, error_message = ?, "
                f"updated_at = ? WHERE comparison_id = ? AND status IN ({', '.join('?' for _ in from_states)})",
                (status, code, message, now(), comparison_id, *from_states)).rowcount == 1

    # -- asking for work ----------------------------------------------------
    async def start(self, comparison_id: str, refresh: bool = False, only: dict[str, Any] | None = None,
                    thorough: bool = False, replace_edited: bool = False) -> dict[str, Any]:
        """Queue the cells that need filling. Asking while a job is active adds what it does not already
        hold, so every accepted cell is read once. Cells the reader edited are only replaced when the
        request says so."""
        if self._closing:
            raise OllamaError("shutting_down", "RAG-PDF is shutting down.")
        cells = await run_in_threadpool(self._studio.cells_to_fill, comparison_id, refresh, only, replace_edited)
        await self._studio.require_models()  # a missing model is said now, not after queueing
        # "Search the whole document" is slow, so it belongs to the one cell it was asked for, never to the job.
        wanted = [[document_id, field, int(bool(thorough and only is not None)), revision, secrets.token_hex(6)]
                  for document_id, field, revision in cells]
        self._loop = asyncio.get_running_loop()
        created = await run_in_threadpool(self._enqueue, comparison_id, wanted, refresh, only is not None)
        if self._closing:
            # Shutdown can arrive while the transaction accepts a new queued job.
            if await run_in_threadpool(self._end, comparison_id, "interrupted", ("queued",)):
                self._publish(comparison_id, {"type": "end"})
        elif created:
            if comparison_id not in self._order:
                self._order.append(comparison_id)
            if self._worker is None or self._worker.done():
                self._worker = self._loop.create_task(self._work())
        return await run_in_threadpool(self.get, comparison_id)  # type: ignore[return-value]

    async def cancel(self, comparison_id: str) -> dict[str, Any] | None:
        if comparison_id in self._order:
            self._order.remove(comparison_id)
        running = self._running
        # The state is written first: the worker can then tell a cancel from a shutdown, and a result
        # arriving now is no longer stored.
        if await run_in_threadpool(self._end, comparison_id, "cancelled"):
            if running is not None and running[0] == comparison_id:
                running[1].cancel()  # stops the model stream
            else:
                self._publish(comparison_id, {"type": "end"})
        return await run_in_threadpool(self.get, comparison_id)

    def request_shutdown(self) -> None:
        """Safe from a signal handler: the running job stops and is recorded as interrupted."""
        self._closing = True
        loop, running = self._loop, self._running
        if loop is not None and not loop.is_closed() and running is not None:
            loop.call_soon_threadsafe(running[1].cancel)

    # -- watching -------------------------------------------------------------
    def _publish(self, comparison_id: str, event: dict[str, Any]) -> None:
        for queue in self._watchers.get(comparison_id, []):
            queue.put_nowait(event)

    async def follow(self, comparison_id: str, job: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        """The job's progress as events. Stopping watching does not stop the job."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._watchers.setdefault(comparison_id, []).append(queue)
        try:
            yield {"type": "start", "total": len(job["remaining"])}
            while True:
                latest = await run_in_threadpool(self.get, comparison_id)
                if queue.empty() and (latest is None or latest["status"] not in ACTIVE):
                    break
                event = await queue.get()
                if event["type"] == "end":
                    continue  # of this run or an earlier one: the job's state decides whether to stop
                yield event
                if event["type"] == "error":
                    return
            yield {"type": "done", "comparison": await run_in_threadpool(self._studio.comparison, comparison_id)}
        finally:
            watchers = self._watchers.get(comparison_id, [])
            if queue in watchers:
                watchers.remove(queue)
            if not watchers:
                self._watchers.pop(comparison_id, None)

    # -- doing it ---------------------------------------------------------------
    async def _work(self) -> None:
        while self._order and not self._closing:
            comparison_id = self._order.pop(0)
            task = asyncio.get_running_loop().create_task(self._run(comparison_id))
            self._running = (comparison_id, task)
            try:
                await task
            except asyncio.CancelledError:
                if not task.cancelled():
                    task.cancel()
                    raise
                if self._closing:
                    await run_in_threadpool(self._end, comparison_id, "interrupted")
            except Exception:  # noqa: BLE001 - one broken job must not stop the queue
                log.exception("comparison job failed")
                await run_in_threadpool(self._end, comparison_id, "failed", ACTIVE,
                                        ("job_failed", "Filling this table failed unexpectedly."))
            finally:
                self._running = None
                self._publish(comparison_id, {"type": "end"})
        while self._order:
            comparison_id = self._order.pop(0)
            await run_in_threadpool(self._end, comparison_id, "interrupted", ("queued",))
            self._publish(comparison_id, {"type": "end"})

    async def _run(self, comparison_id: str) -> None:
        if not await run_in_threadpool(self._begin, comparison_id):
            return
        while True:
            # Taken afresh each time: cells can be added or replaced, and rows or documents removed, while it runs.
            item = await run_in_threadpool(self._take, comparison_id)
            if item is None:
                return
            cell: dict[str, Any] | None = None
            try:
                # A cell edited while it waited is not read at all.
                if not await run_in_threadpool(self._changed_since_queued, comparison_id, item):
                    cell = await self._studio.fill_cell(comparison_id, item[0], item[1], bool(item[2]))
            except OllamaError as exc:
                if exc.code == "shutting_down" and self._closing:
                    await run_in_threadpool(self._end, comparison_id, "interrupted")
                    return
                # Ollama is gone or no model is left: every remaining cell would fail the same way.
                if await run_in_threadpool(self._end, comparison_id, "failed", ("running",), (exc.code, exc.message)):
                    self._publish(comparison_id, {"type": "error", "code": exc.code, "message": exc.message})
                return
            except LibraryError:
                return  # the table was deleted
            outcome = await run_in_threadpool(self._settle, comparison_id, item, cell)
            if outcome is not None and outcome["cell"] is not None:
                self._publish(comparison_id, {"type": "cell", **outcome})

    def _begin(self, comparison_id: str) -> bool:
        with self._db.transaction() as conn:
            return conn.execute("UPDATE comparison_jobs SET status = 'running', updated_at = ? "
                                "WHERE comparison_id = ? AND status = 'queued'", (now(), comparison_id)).rowcount == 1
