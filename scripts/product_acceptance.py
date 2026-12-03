"""Real-model acceptance of the RAG-PDF application.

Starts the actual server with disposable storage inside the checkout
(.local-temp/acceptance-*), uses the locally installed Ollama models, and
exercises the complete user workflow. Nothing here is mocked. Results are
written to docs/product/acceptance/.

    rag-env\\Scripts\\python scripts\\product_acceptance.py

Requires Ollama with a chat model and an embedding model installed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable

import httpx
import pymupdf


ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / "docs" / "product" / "acceptance"
HEADERS = {"X-RAG-PDF": "1"}


def comparison_claims(content: str, sources: list[dict[str, Any]], mars_id: str, hubble_id: str) -> set[str]:
    """Credit each operating location only when its claim cites the matching document."""
    citations = {str(source["n"]): source["document_id"] for source in sources if source["cited"]}
    credited = set()
    for claim in re.split(r"\n|(?<=[.!?;])\s+(?=[^\[])|\b(?:while|whereas)\b", content.casefold()):
        cited = {citations.get(number) for number in re.findall(r"\[(\d+)\]", claim)}
        mars = re.search(r"\b(?:curiosity|mars science laboratory)\b", claim)
        hubble = re.search(r"\bhubble\b", claim)
        crater = re.search(r"\bgale crater\b|\bmars(?:[’']s?)? surface\b|\bsurface of mars\b", claim)
        orbit = re.search(r"\borbits?\b|\b340 miles\b", claim) and "earth" in claim
        altitudes = re.findall(r"\b(\d[\d,]*)\s+miles?\b", claim)
        if mars and crater and mars_id in cited and not orbit:
            credited.add("curiosity")
        if hubble and orbit and hubble_id in cited and not crater and all(value == "340" for value in altitudes):
            credited.add("hubble")
    return credited


class Run:
    def __init__(self) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.dir = ROOT / ".local-temp" / f"acceptance-{stamp}"
        self.dir.mkdir(parents=True)
        self.results: list[dict[str, Any]] = []
        self.observations: list[dict[str, Any]] = []
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.process: subprocess.Popen | None = None
        self.client = httpx.Client(base_url=self.base, headers=HEADERS, timeout=600, trust_env=False)

    # -- server ------------------------------------------------------------
    def start(self) -> float:
        env = {**os.environ, "RAG_PDF_LIBRARY_DIR": str(self.dir / "library"), "RAG_PDF_STATE_DIR": str(self.dir / "state"),
               "RAG_PDF_TEMP_DIR": str(self.dir / "tmp"), "PYTHONUNBUFFERED": "1"}
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        started = time.monotonic()
        self.process = subprocess.Popen([sys.executable, "-m", "backend.product", "--port", str(self.port)], cwd=ROOT, env=env,
                                        stdout=open(self.dir / "server.log", "ab"), stderr=subprocess.STDOUT, creationflags=flags)
        while time.monotonic() - started < 60:
            try:
                if self.client.get("/api/health").status_code == 200:
                    return time.monotonic() - started
            except httpx.HTTPError:
                time.sleep(0.2)
        raise RuntimeError("server did not start")

    def stop(self) -> float:
        assert self.process is not None
        started = time.monotonic()
        if os.name == "nt":
            self.process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            self.process.send_signal(signal.SIGINT)
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise RuntimeError("server did not stop gracefully")
        if self.process.returncode != 0:
            raise RuntimeError(f"server exited with code {self.process.returncode} after a graceful stop")
        return time.monotonic() - started

    # -- helpers -----------------------------------------------------------
    def check(self, name: str, function: Callable[[], Any]) -> Any:
        started = time.monotonic()
        try:
            detail = function()
            self.results.append({"name": name, "ok": True, "seconds": round(time.monotonic() - started, 2), "detail": detail})
            print(f"  PASS  {name} ({time.monotonic() - started:.1f}s)")
            return detail
        except Exception as exc:  # record and continue: a report lists every outcome
            self.results.append({"name": name, "ok": False, "seconds": round(time.monotonic() - started, 2), "detail": repr(exc)})
            print(f"  FAIL  {name}: {exc!r}")
            return None

    def upload(self, path: Path, name: str | None = None) -> dict[str, Any]:
        response = self.client.post("/api/documents", content=path.read_bytes(),
                                    headers={"Content-Type": "application/pdf", "X-Filename": name or path.name})
        response.raise_for_status()
        return response.json()["document"]

    def wait(self, document_id: str, timeout: float = 900) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            document = self.client.get(f"/api/documents/{document_id}").json()
            if document["status"] in {"ready", "failed", "cancelled"}:
                return document
            time.sleep(0.5)
        raise TimeoutError(f"{document_id} not prepared")

    def ask(self, conversation_id: str, question: str) -> dict[str, Any]:
        started = time.monotonic()
        first_token = None
        with self.client.stream("POST", f"/api/conversations/{conversation_id}/messages", json={"content": question}) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                event = json.loads(line)
                if event["type"] == "delta" and first_token is None:
                    first_token = time.monotonic() - started
                if event["type"] == "done":
                    message = event["message"]
                    message["_seconds"] = round(time.monotonic() - started, 1)
                    message["_first_token_seconds"] = round(first_token, 1) if first_token else None
                    return message
                if event["type"] == "error":
                    raise RuntimeError(f"{event['code']}: {event['message']}")
        raise RuntimeError("stream ended without an answer")

    def conversation(self, documents: list[str]) -> str:
        return self.client.post("/api/conversations", json={"document_ids": documents}).json()["id"]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def make_fixtures(directory: Path) -> dict[str, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    document = pymupdf.open()
    for number in range(1, 301):
        page = document.new_page()
        text = f"Section {number}. Routine maintenance log entry {number}: filters inspected, pumps nominal, no anomalies recorded."
        if number == 237:
            text = "Section 237. The secret calibration constant for the spectrometer is 7319, set by the field engineer."
        page.insert_textbox(pymupdf.Rect(72, 72, 520, 760), text, fontsize=11)
    paths["large"] = directory / "maintenance-log-300-pages.pdf"
    document.save(paths["large"])

    document = pymupdf.open()
    page = document.new_page(width=842, height=595)
    page.insert_textbox(pymupdf.Rect(60, 60, 780, 500), "Launch planning memo. The launch window opens on 14 March and closes on 2 April.", fontsize=14)
    page.set_rotation(90)
    paths["rotated"] = directory / "rotated-memo.pdf"
    document.save(paths["rotated"])

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 100), "観測所の報告書", fontname="japan", fontsize=16)
    page.insert_text((72, 140), "この望遠鏡の主鏡の直径は8.2メートルです。", fontname="japan", fontsize=12)
    page.insert_text((72, 170), "観測所は標高4200メートルの山頂にあります。", fontname="japan", fontsize=12)
    paths["japanese"] = directory / "observatory-ja.pdf"
    document.save(paths["japanese"])

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 100), "Confidential.", fontsize=12)
    paths["encrypted"] = directory / "locked.pdf"
    document.save(paths["encrypted"], encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")

    document = pymupdf.open()
    for _ in range(2):
        page = document.new_page()
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 850, 1100), 0)
        pixmap.clear_with(235)
        page.insert_image(page.rect, pixmap=pixmap)
    paths["scanned"] = directory / "scanned.pdf"
    document.save(paths["scanned"])

    paths["malformed"] = directory / "malformed.pdf"
    paths["malformed"].write_bytes(b"%PDF-1.7\n1 0 obj << /Type /Catalog >>\n" + os.urandom(4096))

    document = pymupdf.open()
    for number in range(20):
        page = document.new_page()
        for row in range(3):
            pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 300), 0)
            pixmap.clear_with(40 + 60 * row)
            page.insert_image(pymupdf.Rect(72, 60 + 220 * row, 472, 260 + 220 * row), pixmap=pixmap)
        page.insert_text((72, 40), f"Figure plate {number + 1}: cloud formation samples.", fontsize=10)
    paths["images"] = directory / "image-heavy.pdf"
    document.save(paths["images"])
    return paths


def main() -> int:
    run = Run()
    print(f"Acceptance run in {run.dir}")
    fixtures = make_fixtures(run.dir / "fixtures")
    bundled = {name: ROOT / "data" / "pdf" / file for name, file in {
        "mars": "mars-science-laboratory.pdf", "hubble": "highlights_of_hubbles_exploration_of_the_universe.pdf",
        "voyager": "Voyager Grand Tour PDF.pdf"}.items()}
    status: dict[str, Any] = {}
    docs: dict[str, dict[str, Any]] = {}

    startup = run.check("server starts with an empty library", lambda: {"seconds": round(run.start(), 2)})
    status = run.client.get("/api/status").json()
    run.observations.append({"models": {"chat": status["chat_model"], "embedding": status["embedding_model"]},
                             "ollama": status["ollama"]["version"], "startup": startup})
    run.check("fresh install has no documents or conversations", lambda: _assert(
        run.client.get("/api/documents").json()["documents"] == [] and run.client.get("/api/conversations").json()["conversations"] == []))

    def index_bundled():
        timings = {}
        for name, path in bundled.items():
            started = time.monotonic()
            docs[name] = run.wait(run.upload(path)["id"])
            _assert(docs[name]["status"] == "ready" and docs[name]["chunk_count"] > 0, docs[name])
            timings[name] = {"pages": docs[name]["page_count"], "passages": docs[name]["chunk_count"], "seconds": round(time.monotonic() - started, 1)}
        return timings
    run.check("real PDFs are indexed automatically", index_bundled)

    def grounded(name, question, needles, page, forbidden=()):
        def body():
            conversation = run.conversation([docs[name]["id"]])
            message = run.ask(conversation, question)
            content = message["content"]
            _assert(message["mode"] == "documents", message)
            _assert(all(needle.lower() in content.lower() for needle in needles), content)
            # Faithfulness: facts must stay with the thing the source attributes them to.
            _assert(not any(phrase.lower() in content.lower() for phrase in forbidden), {"misattributed": content})
            cited = [s for s in message["sources"] if s["cited"]]
            _assert(cited, "no citations")
            _assert(any(s["page"] == page and s["document_id"] == docs[name]["id"] for s in cited), [(s["page"], s["document_title"]) for s in cited])
            return {"answer": content, "cited_pages": sorted({s["page"] for s in cited}), "seconds": message["_seconds"],
                    "first_token_seconds": message["_first_token_seconds"], "model": message["model"]}
        return body

    run.check("Mars: rock age and exposure answered from page 2 with citation",
              grounded("mars", "How old was the drilled rock material, and for how long had it been exposed at the surface?", ["4.2 billion", "80 million"], 2,
                       forbidden=["John Klein"]))  # the source dates a *subsequent* sample, not John Klein
    run.check("Hubble: orbit altitude answered from page 2 with citation",
              grounded("hubble", "How many miles above Earth's surface does Hubble orbit?", ["340"], 2))

    def comparison(question: str):
        conversation = run.conversation([docs["mars"]["id"], docs["hubble"]["id"]])
        message = run.ask(conversation, question)
        documents = {s["document_id"] for s in message["sources"]}
        cited_documents = {s["document_id"] for s in message["sources"] if s["cited"]}
        _assert(documents == {docs["mars"]["id"], docs["hubble"]["id"]}, documents)
        # A real comparison cites evidence from both documents, not just retrieves it.
        _assert(cited_documents == documents, {"answer": message["content"], "cited_documents": len(cited_documents)})
        claims = comparison_claims(message["content"], message["sources"], docs["mars"]["id"], docs["hubble"]["id"])
        _assert(claims == {"curiosity", "hubble"}, {"answer": message["content"], "credited": sorted(claims)})
        return {"answer": message["content"], "documents_with_evidence": len(documents), "documents_cited": len(cited_documents)}
    run.check("comparison attributes each operating location and cites both documents",
              lambda: comparison("Compare the two missions: where does each spacecraft operate?"))
    run.check("held-out comparison distinguishes planetary operations from Earth orbit",
              lambda: comparison("Which mission takes measurements on a planet and which observes from an orbit? Name the location for each."))

    def abstention():
        conversation = run.conversation([docs["mars"]["id"]])
        message = run.ask(conversation, "What is the population of Tokyo?")
        run.observations.append({"abstention_answer": message["content"], "notices": message["notices"]})
        lowered = message["content"].lower()
        _assert(any(phrase in lowered for phrase in ("not", "no information", "does not", "doesn't", "don't")), message["content"])
        return {"answer": message["content"]}
    run.check("unanswerable question is not answered from outside knowledge", abstention)

    def general():
        conversation = run.conversation([])
        message = run.ask(conversation, "What is the capital of France? Answer in one word.")
        _assert(message["mode"] == "general" and not message["sources"] and "paris" in message["content"].lower(), message)
        return {"answer": message["content"], "seconds": message["_seconds"]}
    run.check("general question answered without documents", general)

    def follow_up():
        conversation = run.conversation([docs["mars"]["id"]])
        run.ask(conversation, "Which rover does this document describe?")
        message = run.ask(conversation, "How much electrical power did its generator provide at launch?")
        _assert("110" in message["content"], message["content"])
        return {"answer": message["content"]}
    run.check("follow-up question uses conversation context", follow_up)

    # -- reading workspace (real model) -------------------------------------------
    def tool(path: str, body: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        started = time.monotonic()
        with run.client.stream("POST", path, json=body or {}) as response:
            response.raise_for_status()
            events = [json.loads(line) for line in response.iter_lines() if line]
        events.append({"_seconds": round(time.monotonic() - started, 1)})
        return events

    def explain_selection():
        conversation = run.conversation([docs["mars"]["id"]])
        text = "The rover’s electrical power is supplied by a U.S. Department of Energy radioisotope power generator."
        with run.client.stream("POST", f"/api/conversations/{conversation}/messages", json={
                "content": "Explain the selected passage in plain language.",
                "quote": {"document_id": docs["mars"]["id"], "page": 3, "text": text, "rects": []}}) as response:
            response.raise_for_status()
            events = [json.loads(line) for line in response.iter_lines() if line]
        message = next(event for event in events if event["type"] == "done")["message"]
        _assert(message["sources"][0]["text"] == text and message["sources"][0]["cited"], message["content"])
        _assert(any(word in message["content"].lower() for word in ("radioisotope", "plutonium", "generator")), message["content"])
        return {"answer": message["content"]}
    run.check("explaining a selected passage answers from that passage and cites it", explain_selection)

    def automatic_title():
        # The answer stream is left as soon as the answer is done; the title is still written.
        conversation = run.conversation([docs["mars"]["id"]])
        before = run.client.get(f"/api/conversations/{conversation}").json()["title"]
        message = run.ask(conversation, "hey, what did the rover's drill find in the rocks?")
        fallback = run.client.get(f"/api/conversations/{conversation}").json()
        deadline = time.monotonic() + 30
        stored = fallback
        while time.monotonic() < deadline and stored["title_source"] != "model":
            time.sleep(0.25)
            stored = run.client.get(f"/api/conversations/{conversation}").json()
        _assert(stored["title_source"] == "model" and 1 <= len(stored["title"].split()) <= 9, stored)
        _assert(stored["title"].lower() != "hey, what did the rover's drill find in the rocks?", stored["title"])
        return {"before": before, "fallback": fallback["title"], "title": stored["title"], "answer_seconds": message["_seconds"]}
    run.check("a conversation is named by the model after its first answer", automatic_title)

    def overview():
        events = tool(f"/api/documents/{docs['mars']['id']}/overview")
        done = next(event for event in events if event.get("type") == "done")["overview"]
        _assert(len(done["key_points"]) >= 3, done)
        _assert(all(point["cited"] for point in done["key_points"]), done["key_points"])
        _assert(len(done["questions"]) >= 2, done["questions"])
        return {"summary": done["summary"], "key_points": len(done["key_points"]), "questions": done["questions"], "seconds": events[-1]["_seconds"]}
    run.check("overview: grounded key points, each citing a passage, and questions", overview)

    def flashcards():
        events = tool("/api/decks", {"document_ids": [docs["mars"]["id"]], "count": 8})
        done = next(event for event in events if event.get("type") == "done")
        cards = done["deck"]["cards"]
        _assert(len(cards) >= 5, {"cards": len(cards), "rejected": done["rejected"]})
        _assert(all(card["quote"] and card["page"] for card in cards), cards)
        return {"cards": len(cards), "rejected": done["rejected"], "seconds": events[-1]["_seconds"],
                "sample": [(card["front"], card["back"]) for card in cards[:3]]}
    run.check("flashcards: written from passages and checked against them", flashcards)

    def compare_table():
        table = run.client.post("/api/comparisons", json={"document_ids": [docs["mars"]["id"], docs["hubble"]["id"], docs["voyager"]["id"]],
                                                           "fields": ["Launch date", "Power source", "Mass"]}).json()
        events = tool(f"/api/comparisons/{table['id']}/run")
        cells = {(cell["document_id"], cell["field"]): cell for cell in next(e for e in events if e.get("type") == "done")["comparison"]["cells"]}
        launch = {name: cells[(docs[name]["id"], "Launch date")] for name in ("mars", "hubble", "voyager")}
        _assert("2011" in launch["mars"]["value"] and "1990" in launch["hubble"]["value"], launch)
        _assert(launch["voyager"]["status"] == "found" and launch["voyager"]["page"], launch["voyager"])
        # Hubble's document states no power source and none of the documents states a mass: nothing may be invented.
        _assert(cells[(docs["hubble"]["id"], "Power source")]["status"] == "not_found", cells[(docs["hubble"]["id"], "Power source")])
        masses = [cells[(docs[name]["id"], "Mass")] for name in ("mars", "hubble", "voyager")]
        _assert(all(cell["status"] == "not_found" and not cell["value"] and not cell["verified"] for cell in masses), masses)
        found = sum(cell["status"] == "found" for cell in cells.values())
        return {"found": found, "of": len(cells), "verified": sum(cell["verified"] for cell in cells.values()), "seconds": events[-1]["_seconds"],
                "launch": {name: cell["value"] for name, cell in launch.items()}}
    run.check("comparison table: known values found per document, unstated fields left empty", compare_table)

    def library_search():
        result = run.client.get("/api/search", params={"q": "what powers the rover"}).json()
        _assert(result["semantic"] is True and result["passages"], result)
        _assert(result["passages"][0]["document_id"] == docs["mars"]["id"], [(p["document_title"], p["page"]) for p in result["passages"][:3]])
        return {"top": [(p["document_title"], p["page"], p["match"]) for p in result["passages"][:3]]}
    run.check("library search finds passages by meaning", library_search)

    def edge_documents():
        outcome = {}
        for name in ("rotated", "japanese", "encrypted", "scanned", "malformed", "images", "large"):
            started = time.monotonic()
            docs[name] = run.wait(run.upload(fixtures[name])["id"])
            outcome[name] = {"status": docs[name]["status"], "error": docs[name]["error_code"], "warnings": docs[name]["warnings"],
                             "pages": docs[name]["page_count"], "passages": docs[name]["chunk_count"], "seconds": round(time.monotonic() - started, 1)}
        _assert(outcome["encrypted"]["status"] == "failed" and outcome["encrypted"]["error"] == "password_protected", outcome["encrypted"])
        _assert(outcome["malformed"]["status"] == "failed", outcome["malformed"])
        _assert(outcome["scanned"]["status"] == "ready" and "no_text_layer" in outcome["scanned"]["warnings"], outcome["scanned"])
        _assert(outcome["images"]["status"] == "ready" and outcome["large"]["passages"] >= 300, outcome)
        return outcome
    run.check("unusual PDFs are handled clearly (rotated, Japanese, encrypted, scanned, malformed, image-heavy, 300 pages)", edge_documents)

    run.check("rotated page is searchable and cited", grounded("rotated", "When does the launch window open?", ["14 March"], 1))
    run.check("Japanese document is answered", grounded("japanese", "この望遠鏡の主鏡の直径は何メートルですか？", ["8.2"], 1))
    run.check("needle on page 237 of a 300-page PDF is found and cited", grounded("large", "What is the secret calibration constant for the spectrometer?", ["7319"], 237))

    def scanned_only():
        conversation = run.conversation([docs["scanned"]["id"]])
        message = run.ask(conversation, "What does this document say?")
        _assert(message["sources"] == [] and {"code": "no_searchable_documents"} in message["notices"], message)
        return {"answer": message["content"]}
    run.check("scanned-only document gets an honest 'cannot search' reply, not an invented answer", scanned_only)

    def cancellation():
        conversation = run.conversation([])
        deltas = 0
        with run.client.stream("POST", f"/api/conversations/{conversation}/messages",
                               json={"content": "Write a detailed 800-word essay on the history of astronomy."}) as response:
            for line in response.iter_lines():
                if line and json.loads(line)["type"] == "delta":
                    deltas += 1
                    if deltas >= 15:
                        break
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            last = run.client.get(f"/api/conversations/{conversation}").json()["messages"][-1]
            if last["status"] != "streaming":
                break
            time.sleep(0.2)
        _assert(last["status"] == "stopped" and last["content"], last["status"])
        return {"kept_words": len(last["content"].split())}
    run.check("stopping an answer cancels generation and keeps the partial text", cancellation)

    def concurrency():
        conversations = [run.conversation([docs["mars"]["id"]]) for _ in range(2)] + [run.conversation([])]
        outcomes: list[str] = []

        def one(conversation_id: str, question: str) -> None:
            try:
                run.ask(conversation_id, question)
                outcomes.append("done")
            except Exception as exc:
                outcomes.append(repr(exc))
        threads = [threading.Thread(target=one, args=(conversations[0], "Where did Curiosity land?")),
                   threading.Thread(target=one, args=(conversations[1], "What instruments does the rover carry?")),
                   threading.Thread(target=one, args=(conversations[2], "Name three planets."))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(600)
        _assert(outcomes == ["done"] * 3, outcomes)
        return {"answered": len(outcomes)}
    run.check("three simultaneous questions are all answered", concurrency)

    def resources():
        import psutil

        assert run.process is not None
        launcher = psutil.Process(run.process.pid)
        # A Windows venv python.exe is a small redirector; the server is its child.
        tree = [launcher] + [child for child in launcher.children(recursive=True) if child.is_running()]
        rss = sum(process.memory_info().rss for process in tree)
        private = sum(getattr(process.memory_info(), "private", process.memory_info().rss) for process in tree)
        children = [process for process in tree[1:] if "pdf_worker" in " ".join(process.cmdline())]
        ollama = httpx.get("http://127.0.0.1:11434/api/ps", timeout=5, trust_env=False).json().get("models", [])
        return {"server_process_tree_rss_mib": round(rss / 2 ** 20), "server_private_mib": round(private / 2 ** 20),
                "processes": [process.name() for process in tree], "pdf_workers_left_running": len(children),
                "ollama_loaded": [{"name": m["name"], "size_mib": m["size"] // 2 ** 20, "vram_mib": m.get("size_vram", 0) // 2 ** 20} for m in ollama]}
    run.check("resource usage", resources)

    temp = run.dir / "tmp"
    run.check("no leftover temporary files from uploads or extraction",
              lambda: _assert(not [p for p in temp.iterdir() if p.name.startswith(("upload-", "extract-"))] if temp.exists() else True))

    def restart():
        conversations_before = run.client.get("/api/conversations").json()["conversations"]
        stop_seconds = run.stop()
        start_seconds = run.start()
        documents = run.client.get("/api/documents").json()["documents"]
        conversations = run.client.get("/api/conversations").json()["conversations"]
        _assert(len(conversations) == len(conversations_before), (len(conversations), len(conversations_before)))
        _assert(all(doc["status"] in {"ready", "failed"} for doc in documents), [doc["status"] for doc in documents])
        mars_conversation = next(c for c in conversations if c["document_count"] == 1)
        message = run.ask(mars_conversation["id"], "Repeat the age of the drilled rock in one sentence.")
        _assert(message["mode"] == "documents", message["mode"])
        return {"stop_seconds": round(stop_seconds, 1), "start_seconds": round(start_seconds, 1),
                "documents": len(documents), "conversations": len(conversations), "answer_after_restart": message["content"]}
    run.check("restart keeps documents, conversations and selection; answering still works", restart)

    def delete_flow():
        run.client.delete(f"/api/documents/{docs['malformed']['id']}").raise_for_status()
        remaining = {doc["id"] for doc in run.client.get("/api/documents").json()["documents"]}
        _assert(docs["malformed"]["id"] not in remaining)
        return {"remaining": len(remaining)}
    run.check("removing a document", delete_flow)

    run.check("graceful shutdown", lambda: {"seconds": round(run.stop(), 1)})

    passed = sum(result["ok"] for result in run.results)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = {"date": time.strftime("%Y-%m-%d %H:%M:%S %z"), "passed": passed, "total": len(run.results),
              "results": run.results, "observations": run.observations,
              "machine": _machine()}
    # A separate name keeps earlier reports (RAG_PDF_ACCEPTANCE_REPORT=real-model-acceptance-<pass>.json).
    report_name = os.environ.get("RAG_PDF_ACCEPTANCE_REPORT", "real-model-acceptance.json")
    (REPORT_DIR / report_name).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{passed}/{len(run.results)} checks passed. Report: {REPORT_DIR / report_name}")
    shutil.rmtree(run.dir / "fixtures", ignore_errors=True)
    return 0 if passed == len(run.results) else 1


def _assert(condition: Any, detail: Any = None) -> Any:
    if not condition:
        raise AssertionError(detail)
    return detail if detail is not None else True


def _machine() -> dict[str, Any]:
    try:
        import platform

        import psutil

        return {"os": platform.platform(), "cpu": platform.processor(), "logical_cpus": psutil.cpu_count(),
                "ram_gib": round(psutil.virtual_memory().total / 2 ** 30, 1),
                "ram_available_gib_at_end": round(psutil.virtual_memory().available / 2 ** 30, 1)}
    except Exception:
        return {}


if __name__ == "__main__":
    raise SystemExit(main())
