"""docs/product/BUG-HUNT.md, BH-09 and BH-03: the comparison queue and the cells it writes.

Each race is forced with barriers or by acting from inside the step that is raced against, so the
outcome does not depend on timing."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest

from backend.product.db import Database
from backend.product.jobs import ComparisonJobs
from backend.product.studio import Studio
from tests.product.conftest import HEADERS
from tests.product.test_bug_hunt import _until
from tests.product.test_reliability import finished, read, report, start, table, wait


class Gate:
    """Holds the worker's first cell inside its model read until the test lets it go; records every read."""

    def __init__(self, monkeypatch):
        self.entered, self.release = threading.Event(), threading.Event()
        self.read: list[str] = []
        original = Studio._extract

        async def gated(studio, doc, field, *args, **kwargs):
            self.read.append(field)
            first = not self.entered.is_set()
            if first:  # the model call is under way: nothing has been stored for this cell yet
                self.entered.set()
                assert await asyncio.to_thread(self.release.wait, 20)
            return await original(studio, doc, field, *args, **kwargs)

        monkeypatch.setattr(Studio, "_extract", gated)


def ask_cell(harness, comparison, document, field, **body):
    return harness.post(f"/api/comparisons/{comparison['id']}/run",
                        {"background": True, "cell": {"field": field, "document_id": document["id"]}, **body})


def together(*calls):
    with ThreadPoolExecutor(len(calls)) as pool:
        return [future.result(30) for future in [pool.submit(call) for call in calls]]


def fields_of(cells):
    return sorted(cell["field"] for cell in cells)


# -- BH-09 ------------------------------------------------------------------------------
def test_bh09_two_additions_that_read_the_same_queue_are_both_kept(harness, monkeypatch):
    gate = Gate(monkeypatch)
    document = report(harness)
    comparison = table(harness, [document], ["Mass", "Authors", "Methods"])
    assert ask_cell(harness, comparison, document, "Mass").status_code == 202
    assert gate.entered.wait(20)
    # Both requests have decided what to add before either changes the queue.
    barrier = threading.Barrier(2)
    original = Studio.cells_to_fill

    def decided(studio, *args, **kwargs):
        result = original(studio, *args, **kwargs)
        barrier.wait(15)
        return result

    monkeypatch.setattr(Studio, "cells_to_fill", decided)
    responses = together(lambda: ask_cell(harness, comparison, document, "Authors"),
                         lambda: ask_cell(harness, comparison, document, "Methods"))
    monkeypatch.setattr(Studio, "cells_to_fill", original)
    assert [r.status_code for r in responses] == [202, 202]
    job = read(harness, comparison)["job"]
    assert sorted(item["field"] for item in job["remaining"]) == ["Authors", "Mass", "Methods"] and job["total"] == 3
    gate.release.set()
    done = wait(harness, comparison, finished)
    assert fields_of(done["cells"]) == ["Authors", "Mass", "Methods"]
    assert (done["job"]["status"], done["job"]["done"], done["job"]["total"]) == ("completed", 3, 3)
    assert sorted(gate.read) == ["Authors", "Mass", "Methods"]  # each read once


def test_bh09_an_addition_while_a_result_is_being_stored_is_not_overwritten(harness, monkeypatch):
    document = report(harness)
    comparison = table(harness, [document], ["Mass", "Authors"])
    original = Studio.write_cell
    added: list = []
    threads: list = []

    def storing(studio, conn, comparison_id, cell):
        original(studio, conn, comparison_id, cell)
        if cell["field"] == "Mass" and not threads:
            # Inside the worker's transaction: this request must wait for it, then add to what it left.
            thread = threading.Thread(target=lambda: added.append(ask_cell(harness, comparison, document, "Authors")))
            threads.append(thread)
            thread.start()
            time.sleep(0.5)

    monkeypatch.setattr(Studio, "write_cell", storing)
    ask_cell(harness, comparison, document, "Mass")
    _until(lambda: added, 20)
    threads[0].join(20)
    done = wait(harness, comparison, lambda c: finished(c) and len(c["cells"]) == 2)
    assert added[0].status_code == 202 and fields_of(done["cells"]) == ["Authors", "Mass"]
    assert done["job"]["done"] == done["job"]["total"]


def test_bh09_an_addition_as_the_job_is_about_to_complete_is_read(harness, monkeypatch):
    document = report(harness)
    comparison = table(harness, [document], ["Mass", "Authors"])
    original = ComparisonJobs._take
    added: list = []

    def take(jobs, comparison_id):
        with jobs._db.connect() as conn:
            row = conn.execute("SELECT done FROM comparison_jobs WHERE comparison_id = ?", (comparison_id,)).fetchone()
        if row["done"] == 1 and not added:  # the queue is empty and completion is next
            added.append(ask_cell(harness, comparison, document, "Authors"))
        return original(jobs, comparison_id)

    monkeypatch.setattr(ComparisonJobs, "_take", take)
    ask_cell(harness, comparison, document, "Mass")
    done = wait(harness, comparison, lambda c: finished(c) and len(c["cells"]) == 2)
    assert added and added[0].status_code == 202 and (done["job"]["done"], done["job"]["total"]) == (2, 2)


def test_bh09_many_simultaneous_requests_each_run_once(harness, monkeypatch):
    gate = Gate(monkeypatch)
    document = report(harness)
    fields = [f"Fact {index}" for index in range(12)]
    comparison = table(harness, [document], fields)
    ask_cell(harness, comparison, document, fields[0])
    assert gate.entered.wait(20)
    # Every other cell, each asked for twice at the same moment.
    responses = together(*[lambda field=field: ask_cell(harness, comparison, document, field) for field in fields[1:] * 2])
    assert {r.status_code for r in responses} == {202}
    assert read(harness, comparison)["job"]["total"] == 12
    gate.release.set()
    done = wait(harness, comparison, finished)
    assert fields_of(done["cells"]) == sorted(fields) and sorted(gate.read) == sorted(fields)
    assert (done["job"]["done"], done["job"]["total"], done["job"]["remaining"]) == (12, 12, [])


def test_bh09_two_first_requests_make_one_job_holding_both(harness, monkeypatch):
    document = report(harness)
    comparison = table(harness, [document], ["Mass", "Authors"])
    barrier = threading.Barrier(2)
    original = Studio.cells_to_fill

    def decided(studio, *args, **kwargs):
        result = original(studio, *args, **kwargs)
        barrier.wait(15)
        return result

    monkeypatch.setattr(Studio, "cells_to_fill", decided)
    responses = together(lambda: ask_cell(harness, comparison, document, "Mass"),
                         lambda: ask_cell(harness, comparison, document, "Authors"))
    assert [r.status_code for r in responses] == [202, 202]
    done = wait(harness, comparison, lambda c: finished(c) and len(c["cells"]) == 2)
    assert done["job"]["status"] == "completed" and done["job"]["total"] == 2


def test_bh09_adding_and_cancelling_leave_every_cell_accounted_for(harness, monkeypatch):
    gate = Gate(monkeypatch)
    document = report(harness)
    comparison = table(harness, [document])
    ask_cell(harness, comparison, document, "Mass")
    assert gate.entered.wait(20)
    job = start(harness, comparison)  # "fill remaining" while one cell is being read adds the others
    assert job["total"] == 4
    again = harness.post(f"/api/comparisons/{comparison['id']}/run", {"background": True, "refresh": True})
    assert again.status_code == 409 and again.json()["error"]["code"] == "job_active"
    cancelled = harness.post(f"/api/comparisons/{comparison['id']}/cancel").json()["job"]
    assert cancelled["status"] == "cancelled" and len(cancelled["remaining"]) == 4
    gate.release.set()
    time.sleep(0.4)
    assert read(harness, comparison)["cells"] == []  # a result arriving after Cancel is not stored
    resumed = start(harness, comparison)
    assert resumed["total"] == 4 and len(wait(harness, comparison, finished)["cells"]) == 4


def test_shutdown_interrupts_running_and_queued_comparisons(harness, monkeypatch):
    gate = Gate(monkeypatch)
    document = report(harness)
    running = table(harness, [document], ["Mass"])
    queued = table(harness, [document], ["Authors"])
    start(harness, running)
    assert gate.entered.wait(20)
    assert start(harness, queued)["status"] == "queued"

    try:
        harness.app.app_state.services.studio.jobs.request_shutdown()
        for comparison, field in ((running, "Mass"), (queued, "Authors")):
            job = wait(harness, comparison, finished, timeout=3)["job"]
            assert job["status"] == "interrupted"
            assert job["remaining"] == [{"document_id": document["id"], "field": field}]
    finally:
        gate.release.set()


def test_bh09_a_restart_keeps_the_accepted_cells_listed_and_resume_reads_them(harness, monkeypatch):
    gate = Gate(monkeypatch)
    document = report(harness)
    comparison = table(harness, [document], ["Mass", "Authors"])
    ask_cell(harness, comparison, document, "Mass")
    assert gate.entered.wait(20)
    ask_cell(harness, comparison, document, "Authors")
    restarted = ComparisonJobs(Database(harness.config.database_path), None)  # what a new process does
    job = restarted.get(comparison["id"])
    assert job["status"] == "interrupted" and sorted(i["field"] for i in job["remaining"]) == ["Authors", "Mass"]
    gate.release.set()
    wait(harness, comparison, finished)
    assert start(harness, comparison)["total"] == 2
    assert len(wait(harness, comparison, finished)["cells"]) == 2


# -- BH-03 ------------------------------------------------------------------------------
def edit_cell(harness, comparison, document, field, value):
    response = harness.client.put(f"/api/comparisons/{comparison['id']}/cells", headers=HEADERS,
                                  json={"document_id": document["id"], "field": field, "value": value})
    assert response.status_code == 200, response.text
    return response.json()


def cell_of(current, field):
    return next(cell for cell in current["cells"] if cell["field"] == field)


def exported(harness, comparison, kind="csv"):
    return harness.client.get(f"/api/comparisons/{comparison['id']}/export?format={kind}").text


@pytest.mark.parametrize("value", ["my correction", ""], ids=["corrected", "cleared"])
def test_bh03_an_edit_made_while_the_cell_is_read_wins(harness, monkeypatch, value):
    gate = Gate(monkeypatch)
    document = report(harness)
    comparison = table(harness, [document], ["Mass"])
    ask_cell(harness, comparison, document, "Mass")
    assert gate.entered.wait(20)
    edit_cell(harness, comparison, document, "Mass", value)
    gate.release.set()
    done = wait(harness, comparison, finished)
    cell = cell_of(done, "Mass")
    assert (cell["value"], cell["reason"]) == (value, "manual")
    assert (done["job"]["status"], done["job"]["done"], done["job"]["remaining"]) == ("completed", 1, [])
    assert ("my correction (edited)" if value else "Left empty (edited)") in exported(harness, comparison)


def test_bh03_an_edit_made_while_the_cell_waits_its_turn_wins_and_is_not_read(harness, monkeypatch):
    gate = Gate(monkeypatch)
    document = report(harness)
    comparison = table(harness, [document], ["Mass", "Authors"])
    start(harness, comparison)
    assert gate.entered.wait(20)
    edit_cell(harness, comparison, document, "Authors", "typed by hand")
    gate.release.set()
    done = wait(harness, comparison, finished)
    assert cell_of(done, "Authors")["value"] == "typed by hand" and gate.read == ["Mass"]
    assert (done["job"]["done"], done["job"]["total"]) == (2, 2)


def test_bh03_an_edit_over_an_earlier_value_wins_and_persists_into_exports(harness, monkeypatch):
    document = report(harness)
    comparison = table(harness, [document], ["Mass"])
    start(harness, comparison)
    wait(harness, comparison, finished)
    gate = Gate(monkeypatch)
    ask_cell(harness, comparison, document, "Mass")
    assert gate.entered.wait(20)
    edit_cell(harness, comparison, document, "Mass", "730 kg")
    gate.release.set()
    wait(harness, comparison, finished)
    assert cell_of(read(harness, comparison), "Mass")["value"] == "730 kg"
    with Database(harness.config.database_path).connect() as conn:  # as a new process would see it
        row = conn.execute("SELECT value, reason FROM comparison_cells").fetchone()
    assert (row["value"], row["reason"]) == ("730 kg", "manual")
    assert "730 kg" in exported(harness, comparison, "md") and "edited" in exported(harness, comparison, "md")


def test_bh03_cancelling_a_replacement_keeps_the_edit(harness, monkeypatch):
    document = report(harness)
    comparison = table(harness, [document], ["Mass"])
    edit_cell(harness, comparison, document, "Mass", "mine")
    gate = Gate(monkeypatch)
    assert ask_cell(harness, comparison, document, "Mass", replace_edited=True).status_code == 202
    assert gate.entered.wait(20)
    harness.post(f"/api/comparisons/{comparison['id']}/cancel")
    gate.release.set()
    time.sleep(0.4)
    assert cell_of(read(harness, comparison), "Mass")["value"] == "mine"


def test_bh03_edited_cells_are_replaced_only_when_asked_for(harness):
    document = report(harness)
    comparison = table(harness, [document], ["Mass", "Authors"])
    start(harness, comparison)
    wait(harness, comparison, finished)
    edit_cell(harness, comparison, document, "Mass", "my value")
    # Filling again from scratch leaves it.
    again = start(harness, comparison, refresh=True)
    assert again["total"] == 1
    assert cell_of(wait(harness, comparison, finished), "Mass")["value"] == "my value"
    # Looking that cell up again says what it would cost, and does nothing.
    refused = ask_cell(harness, comparison, document, "Mass")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "cell_edited"
    # Asked for explicitly, it is replaced.
    assert ask_cell(harness, comparison, document, "Mass", replace_edited=True).status_code == 202
    assert cell_of(wait(harness, comparison, finished), "Mass")["reason"] != "manual"
    edit_cell(harness, comparison, document, "Mass", "my value")
    assert start(harness, comparison, refresh=True, replace_edited=True)["total"] == 2
    assert cell_of(wait(harness, comparison, finished), "Mass")["reason"] != "manual"


def test_bh03_a_later_request_to_replace_runs_even_while_the_older_read_is_under_way(harness, monkeypatch):
    gate = Gate(monkeypatch)
    document = report(harness)
    comparison = table(harness, [document], ["Mass"])
    ask_cell(harness, comparison, document, "Mass")
    assert gate.entered.wait(20)
    edit_cell(harness, comparison, document, "Mass", "typed meanwhile")
    assert ask_cell(harness, comparison, document, "Mass", replace_edited=True).status_code == 202
    gate.release.set()
    done = wait(harness, comparison, finished)
    # The older read is discarded; the newer, explicit request is what ran.
    assert gate.read == ["Mass", "Mass"] and cell_of(done, "Mass")["reason"] != "manual"
    assert (done["job"]["done"], done["job"]["total"]) == (1, 1)
