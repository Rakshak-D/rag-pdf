"""Automatic conversation titles, how comparison cells are judged, edited cells, and study activity."""

from __future__ import annotations

import json
import sqlite3

from backend.product.chat import clean_model_title, fallback_title, is_meaningful
from backend.product.studio import judge_extraction
from tests.product.conftest import HEADERS
from tests.product.test_workspace import HUBBLE, MARS, ready, stream


# -- titles ---------------------------------------------------------------------------
def test_fallback_titles_name_the_topic_without_the_filler():
    assert fallback_title("Hi, can you please tell me about the Voyager grand tour?") == "Voyager grand tour"
    assert fallback_title("What powers the Curiosity rover?") == "What powers the Curiosity rover"
    long = fallback_title("Could you compare the instruments carried by Curiosity with those on earlier Mars rovers and landers")
    assert len(long) <= 52 and not long.endswith(("and", "with", "the", "…"))
    quote = {"document_id": "a" * 24, "page": 1, "text": "The drilled rock was 4.2 billion years old.", "rects": []}
    assert fallback_title("Explain the selected passage in plain language.", quote).startswith("The drilled rock")
    assert not is_meaningful("hi") and not is_meaningful("thanks!") and is_meaningful("rover power")
    assert is_meaningful("?", quote)


def test_model_titles_are_cleaned_or_rejected():
    assert clean_model_title('Title: "Voyager Grand Tour."') == "Voyager Grand Tour"
    assert clean_model_title("**Mars rover power [1]**") == "Mars rover power"
    for bad in ("", "New conversation", "Question", "a b c d e f g h i j", "...", None, 42, "x" * 80):
        assert clean_model_title(bad) is None


def test_names_lowercased_by_the_model_are_restored_from_the_conversation():
    from backend.product.chat import restore_names

    assert restore_names("Romeo and juliet summary", "Question: Summarize Romeo and Juliet.") == "Romeo and Juliet summary"
    assert restore_names("nasa missions", "Answer: The NASA probes flew.") == "NASA missions"
    # Words capitalised only at a line start, in a heading or in a subject line are not names.
    assert restore_names("Requesting heater repair",
                         "Question: a broken heater\nAnswer: Subject: Heater Repair Request\n- Heater is broken") == "Requesting heater repair"


def test_a_short_greeting_waits_for_a_real_question(harness):
    conversation = harness.post("/api/conversations").json()
    harness.ask(conversation["id"], "hi")
    stored = harness.client.get(f"/api/conversations/{conversation['id']}").json()
    assert stored["title"] == "New conversation" and stored["title_source"] == "auto"
    assert harness.fake.title_requests == [] and harness.titles == []
    harness.ask(conversation["id"], "How far is Jupiter from the Sun?")
    stored = harness.client.get(f"/api/conversations/{conversation['id']}").json()
    assert stored["title"] == "Far Jupiter From Sun" and stored["title_source"] == "model"
    # Titled once: later answers do not ask again.
    harness.ask(conversation["id"], "And Saturn?")
    assert len(harness.fake.title_requests) == 1


def test_title_request_reuses_the_answer_model_and_its_memory_settings(harness):
    conversation = harness.post("/api/conversations").json()
    harness.ask(conversation["id"], "What is the speed of light in a vacuum?")
    answer, title = harness.fake.answer_requests[-1], harness.fake.title_requests[-1]
    assert title["model"] == answer["model"]
    # Same context size and keep-alive, so Ollama keeps the loaded model instead of reloading it.
    assert title["options"]["num_ctx"] == answer["options"]["num_ctx"] and title["keep_alive"] == answer["keep_alive"]
    assert title["options"]["num_predict"] <= 64


def test_unusable_model_title_keeps_the_readable_fallback(harness):
    harness.fake.structured = lambda body: json.dumps({"title": "Question"})
    conversation = harness.post("/api/conversations").json()
    harness.ask(conversation["id"], "Please explain how solar arrays power the Hubble telescope")
    stored = harness.client.get(f"/api/conversations/{conversation['id']}").json()
    assert stored["title"] == "Explain how solar arrays power the Hubble telescope" and stored["title_source"] == "auto"
    assert harness.titles == []


def test_a_rename_during_title_generation_wins(harness):
    conversation = harness.post("/api/conversations").json()
    path = harness.config.database_path

    def rename_then_reply(body):
        with sqlite3.connect(path) as conn:  # the user renames while the title is being written
            conn.execute("UPDATE conversations SET title = 'My notes', title_source = 'manual' WHERE id = ?", (conversation["id"],))
        return json.dumps({"title": "Generated Title"})

    harness.fake.structured = rename_then_reply
    harness.ask(conversation["id"], "Which planets did Voyager 2 visit?")
    stored = harness.client.get(f"/api/conversations/{conversation['id']}").json()
    assert stored["title"] == "My notes" and stored["title_source"] == "manual" and harness.titles == []


def test_renamed_and_titled_conversations_are_never_retitled(harness):
    conversation = harness.post("/api/conversations").json()
    renamed = harness.client.patch(f"/api/conversations/{conversation['id']}", json={"title": "Reading list"}, headers=HEADERS)
    assert renamed.json()["title_source"] == "manual"
    harness.ask(conversation["id"], "Which planets did Voyager 2 visit?")
    assert harness.client.get(f"/api/conversations/{conversation['id']}").json()["title"] == "Reading list"
    assert harness.fake.title_requests == []
    named = harness.post("/api/conversations", {"title": "Given at creation"}).json()
    assert named["title_source"] == "manual"


def test_failed_answers_get_no_model_title(harness):
    conversation = harness.post("/api/conversations").json()
    harness.fake.fail_chat = "model crashed"
    harness.ask(conversation["id"], "What is the boiling point of water?")
    stored = harness.client.get(f"/api/conversations/{conversation['id']}").json()
    assert stored["title"] == "What is the boiling point of water" and stored["title_source"] == "auto"
    assert harness.fake.title_requests == []


def test_conversations_list_carries_the_title_source(harness):
    conversation = harness.post("/api/conversations").json()
    harness.ask(conversation["id"], "How does a radioisotope generator work?")
    listed = harness.client.get("/api/conversations").json()["conversations"]
    assert listed[0]["title_source"] == "model" and listed[0]["title"] == harness.titles[0]["title"]


# -- comparison judging -------------------------------------------------------------------
PASSAGES = [
    {"page": 1, "text": "Voyager 2 launched on August 20, 1977, and Voyager 1 followed on September 5, 1977.", "rects": []},
    {"page": 3, "text": "Each spacecraft carried three radioisotope thermoelectric generators.", "rects": [[1, 2, 3, 4]]},
]


def test_a_value_the_cited_passage_words_is_a_candidate_not_yet_verified():
    cell = judge_extraction("Launch date", {"found": True, "value": "August 20, 1977", "excerpt": 1}, PASSAGES)
    assert cell["status"] == "found" and cell["verified"] is False and cell["page"] == 1 and cell["reason"] == "relation_unchecked"


def test_a_wrong_citation_moves_to_the_passage_that_states_the_value():
    cell = judge_extraction("Power source", {"found": True, "value": "radioisotope thermoelectric generators", "excerpt": 1}, PASSAGES)
    assert cell["reason"] == "relation_unchecked" and cell["page"] == 3 and cell["rects"] == [[1, 2, 3, 4]]


def test_paraphrase_is_kept_for_checking_and_invention_is_marked_unsupported():
    partial = judge_extraction("Power source", {"found": True, "value": "nuclear batteries using radioisotope", "excerpt": 2}, PASSAGES)
    assert partial["status"] == "found" and partial["verified"] is False and partial["reason"] == "partial"
    invented = judge_extraction("Mass", {"found": True, "value": "722 kilograms", "excerpt": 2}, PASSAGES)
    assert invented["status"] == "found" and invented["reason"] == "unsupported" and invented["page"] == 3
    uncited = judge_extraction("Mass", {"found": True, "value": "722 kilograms", "excerpt": 9}, PASSAGES)
    assert uncited["reason"] == "unsupported" and "page" not in uncited


def test_missing_values_and_placeholders_are_not_stated():
    for data in ({"found": False, "value": "", "excerpt": 1}, {"found": True, "value": "Not mentioned", "excerpt": 1},
                 {"found": True, "value": "Mass", "excerpt": 1}, {"found": False, "value": "722 kg", "excerpt": 0}):
        cell = judge_extraction("Mass", data, PASSAGES)
        assert cell["status"] == "not_found" and cell["reason"] == "not_stated", data
    assert judge_extraction("Mass", {"value": ""}, PASSAGES)["status"] == "failed"


def test_model_errors_fail_one_cell_and_the_run_continues(harness):
    mars = ready(harness)
    hubble = ready(harness, HUBBLE, "Hubble.pdf")
    table = harness.post("/api/comparisons", {"document_ids": [mars["id"], hubble["id"]], "fields": ["Launch date"]}).json()
    harness.fake.fail_chat = "model crashed"
    status, events = stream(harness, f"/api/comparisons/{table['id']}/run")
    assert status == 200 and events[-1]["type"] == "done"
    cells = [event["cell"] for event in events if event["type"] == "cell"]
    assert len(cells) == 2 and all(cell["status"] == "failed" and cell["reason"] == "model_error" for cell in cells)
    harness.fake.fail_chat = None
    status, events = stream(harness, f"/api/comparisons/{table['id']}/run")  # failed cells are filled on the next run
    assert [event["cell"]["status"] for event in events if event["type"] == "cell"] == ["found", "found"]


def test_field_lookups_search_with_a_question_form(harness):
    mars = ready(harness, MARS)
    table = harness.post("/api/comparisons", {"document_ids": [mars["id"]], "fields": ["Launch date"]}).json()
    calls = harness.fake.embed_calls
    stream(harness, f"/api/comparisons/{table['id']}/run")
    assert harness.fake.embed_calls == calls + 1  # both query forms in one embedding call


def test_editing_a_cell_keeps_its_evidence_and_marks_it(harness):
    mars = ready(harness)
    table = harness.post("/api/comparisons", {"document_ids": [mars["id"]], "fields": ["Launch date", "Mass"]}).json()
    stream(harness, f"/api/comparisons/{table['id']}/run")
    url = f"/api/comparisons/{table['id']}/cells"
    edited = harness.client.put(url, headers=HEADERS, json={"document_id": mars["id"], "field": "Launch date", "value": "26 November 2011"})
    cell = next(c for c in edited.json()["cells"] if c["field"] == "Launch date")
    assert cell["value"] == "26 November 2011" and cell["reason"] == "manual" and cell["page"] == 1 and cell["quote"]
    cleared = harness.client.put(url, headers=HEADERS, json={"document_id": mars["id"], "field": "Mass", "value": "  "})
    assert next(c for c in cleared.json()["cells"] if c["field"] == "Mass")["status"] == "not_found"
    assert harness.client.put(url, headers=HEADERS, json={"document_id": mars["id"], "field": "Nope", "value": "x"}).status_code == 400
    assert harness.client.put(url, json={"document_id": mars["id"], "field": "Mass", "value": "x"}).status_code == 403
    # Edited cells are not overwritten by "Fill remaining".
    status, again = stream(harness, f"/api/comparisons/{table['id']}/run")
    assert again[0] == {"type": "start", "total": 0}


# -- study activity ------------------------------------------------------------------------
def test_activity_counts_real_reviews_by_local_day_and_forecasts_due_cards(harness):
    pages = ["The Voyager probes carried golden records with sounds and images from Earth for any finder. " * 3,
             "Jupiter has a great red spot that is a storm larger than the whole planet Earth itself. " * 3,
             "Saturn has rings made mostly of ice particles with a smaller amount of rocky debris. " * 3]
    doc = ready(harness, pages[0], "Voyager.pdf", *pages[1:])
    status, events = stream(harness, "/api/decks", {"document_ids": [doc["id"]], "count": 8})
    deck = events[-1]["deck"]
    cards = deck["cards"]
    assert len(cards) >= 3
    empty = harness.client.get("/api/study/activity?tz=330").json()
    assert empty["reviews"] == 0 and empty["recall"] is None and empty["forecast"][0] == len(cards) and len(empty["days"]) == 84
    for card, grade in zip(cards, ["good", "easy", "again"]):
        assert harness.client.post(f"/api/decks/{deck['id']}/cards/{card['id']}/review", json={"grade": grade}, headers=HEADERS).status_code == 200
    activity = harness.client.get("/api/study/activity?tz=330").json()
    assert activity["reviewed_today"] == 3 and activity["days"][-1] == 3 and activity["streak"] == 1
    assert activity["recall"] == round(2 / 3, 3)
    # "again" is due in ten minutes (today); "good" moves to box 1 (tomorrow); "easy" to box 2 (in two days).
    assert activity["forecast"][0] == len(cards) - 2 and activity["forecast"][1] == 1 and activity["forecast"][2] == 1
    assert harness.client.get("/api/study/activity?tz=nonsense").status_code == 200


def test_naming_on_request_covers_older_and_renamed_conversations(harness):
    conversation = harness.post("/api/conversations").json()
    url = f"/api/conversations/{conversation['id']}/title"
    # Nothing answered yet: nothing to name it from, and the title is left alone.
    early = harness.client.post(url, json={}, headers=HEADERS)
    assert early.status_code == 422 and early.json()["error"]["code"] == "title_unavailable"
    harness.ask(conversation["id"], "How far is Jupiter from the Sun?")
    harness.client.patch(f"/api/conversations/{conversation['id']}", json={"title": "jupiter??"}, headers=HEADERS)
    named = harness.client.post(url, json={}, headers=HEADERS)
    assert named.status_code == 200 and named.json()["title"] == "Far Jupiter From Sun" and named.json()["title_source"] == "model"
    harness.fake.structured = lambda body: json.dumps({"title": "Question"})
    harness.client.patch(f"/api/conversations/{conversation['id']}", json={"title": "Mine"}, headers=HEADERS)
    failed = harness.client.post(url, json={}, headers=HEADERS)
    stored = harness.client.get(f"/api/conversations/{conversation['id']}").json()
    assert failed.status_code == 422 and stored["title"] == "Mine" and stored["title_source"] == "manual"
