"""docs/product/BUG-HUNT.md, BH-02: "verified" needs the relationship, not the wording.

The model's judgement itself is measured against real Ollama (scripts/compare_relation_check.py);
these tests cover the rules and what the application does with each judgement."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.product import verification
from backend.product.studio import Studio, judge_extraction
from tests.product.conftest import HEADERS, pdf_bytes
from tests.product.test_reliability import finished, read, start, table, wait


ENERGY = "Measurements suggest that the expansion of the universe is accelerating because of dark energy."
SHARE = "Dark energy makes up 70 percent of the mass and energy in the universe."


def passage(text):
    return [{"page": 3, "text": text, "rects": []}]


@pytest.mark.parametrize("field,value,text", [("Power source", "dark energy", ENERGY),
                                              ("Mass", "70 percent of the mass and energy in the universe", SHARE)])
def test_bh02_the_ledgers_two_calls_are_never_verified_by_wording(field, value, text):
    cell = judge_extraction(field, {"found": True, "value": value, "excerpt": 1}, passage(text))
    assert cell.get("verified") is not True


@pytest.mark.parametrize("field,value,wrong", [
    ("Mass", "70 percent of the mass and energy in the universe", True),
    ("Peak electrical power", "11 square metres", True),
    ("Total cost", "42 metres", True),
    ("Orbit altitude", "310 kg", True),
    ("Efficacy percentage", "0.5 kg", True),
    # Equivalent units, and values whose unit is not recognised, are left to the audit.
    ("Mass", "more than 10 times as massive as the earlier rovers", True),
    ("Mass ratio", "10 times as massive as the reference", False),
    ("Mass", "722 kg", False),
    ("Mass", "1.9 x 10^27 kg", False),
    ("Launch weight", "25,500 pounds", False),
    ("Total cost", "1.2 million pounds", False),
    ("Total cost", "$2.5 billion", False),
    ("Mass", "722 kilogrammes (1,592 lb)", False),
    ("Orbit altitude", "340 miles", False),
    ("Distance", "13.8 billion light-years", False),
    ("Mass", "two stone", False),
    ("Mass fraction percentage", "70 percent", False),
    ("Storage temperature", "2 to 8 degrees Celsius", False),
    ("Floor area", "900 square metres", False),
    ("Power source", "two solar arrays", False),
    ("Key finding", "densities rose by 62 percent", False),
])
def test_bh02_only_a_value_in_units_of_another_kind_is_refused_without_the_model(field, value, wrong):
    assert verification.wrong_units(field, value) is wrong


def test_bh02_the_audit_sees_the_sentence_and_the_one_before_it():
    text = ("Filler sentence number one is here. " * 8 + "The probe was launched in 1977. It weighed 722 kg at that time. "
            + "More unrelated text follows here. " * 8)
    shown = verification.statement("722 kg", text)
    assert "It weighed 722 kg" in shown and "launched in 1977" in shown and len(shown) < 300


@pytest.mark.parametrize("problem,describes,field,expected", [
    ("none", "the mass of the probe", "Mass", "confirmed"),
    ("belongs to something else", "the mass of Jupiter", "Mass", "refused"),
    ("belongs to one part, item or subgroup", "the mass of the payload", "Launch mass", "refused"),
    ("is a different property", "the cause of the acceleration", "Power source", "refused"),
    ("was only planned or estimated", "the finish date of the work", "Completion date", "planned"),
    ("none", "the planned completion date of the work", "Completion date", "planned"),
    ("none", "the expected lifetime of the satellite", "Design lifetime", "confirmed"),
    ("probably fine", "x", "Mass", "unclear"),
    (None, "x", "Mass", "unclear"),
])
def test_bh02_what_each_audit_reply_is_worth(problem, describes, field, expected):
    assert verification.verdict(field, {"problem": problem, "describes": describes}) == expected


@pytest.mark.parametrize("field,describes,verified", [
    # The reply the real model gave for the ledger's "dark energy": right description, wrong verdict.
    ("Power source", "the cause of the universe's accelerated expansion", False),
    ("Power source", "the power source of the telescope", True),
    ("Launch date", "the day the craft was launched", True),
    ("Key finding", "the rise in juvenile trout densities", True),  # narrative fields describe the content
])
def test_bh02_a_confirmation_counts_only_if_the_description_names_the_field(field, describes, verified):
    outcome = verification.verdict(field, {"problem": "none", "describes": describes})
    assert (outcome == "confirmed") is verified


@pytest.mark.parametrize("value,several", [
    ("50 million and over 100 million solar masses", True),
    ("Dark matter makes up most of the mass. Black holes weighed 50 million solar masses.", True),
    ("722 kg; 825 kg", True),
    ("50 million and 100 million, respectively", True),
    ("2 to 8 degrees Celsius", False),
    ("April 2016 until October 2021", False),
    ("between 2 and 8 degrees", False),
    ("722 kilograms (1,592 lb)", False),
    ("1.9 x 10^27 kg", False),
    ("August 20, 1977", False),
])
def test_bh02_several_figures_run_together_are_not_one_value(value, several):
    assert verification.several_values(value) is several


class Model:
    """Extracts a scripted value and gives a scripted audit reply; records the audit prompts."""

    def __init__(self, value, audit):
        self.value, self.audit, self.audits = value, audit, []

    def __call__(self, body):
        required = body["format"]["required"]
        if "problem" in required:
            self.audits.append(body["messages"][-1]["content"])
            return self.audit
        if "others" in required:
            return json.dumps({"others": []})
        return json.dumps({"found": True, "value": self.value, "excerpt": 1})


def one_cell(harness, text, field, value, audit):
    model = Model(value, audit)
    harness.fake.structured = model
    document = harness.wait_document(harness.upload(pdf_bytes(text), "Hubble.pdf")["id"])
    comparison = table(harness, [document], [field])
    start(harness, comparison)
    done = wait(harness, comparison, finished)
    return done["cells"][0], model, comparison


def audit_reply(problem, describes="the value"):
    return json.dumps({"describes": describes, "problem": problem})


def test_bh02_a_value_the_audit_refuses_leaves_the_cell_empty(harness):
    cell, model, comparison = one_cell(harness, ENERGY, "Power source", "dark energy",
                                       audit_reply("is a different property", "the cause of the acceleration"))
    assert (cell["status"], cell["value"], cell["verified"]) == ("not_found", "", False)
    assert model.audits and "dark energy" in model.audits[0] and "Field: Power source" in model.audits[0]
    assert len(model.audits) == 1  # the same candidate is not audited again in later passes
    assert "dark energy" not in harness.client.get(f"/api/comparisons/{comparison['id']}/export?format=csv").text


def test_unconfirmed_power_source_is_empty_in_compare_and_exports(harness):
    cell, _, comparison = one_cell(harness, ENERGY, "Power source", "dark energy",
                                  audit_reply("none", "the cause of the acceleration"))
    assert (cell["status"], cell["value"], cell["verified"]) == ("not_found", "", False)
    assert "dark energy" not in harness.client.get(f"/api/comparisons/{comparison['id']}/export?format=csv").text


@pytest.mark.parametrize("passage,audit,expected", [
    ("The beacon is powered by a zinc battery.", audit_reply("none", "the power source of the beacon"), "zinc battery"),
    ("The calibration cart is powered by a zinc battery. The beacon relays readings.",
     audit_reply("belongs to something else", "the power source of the calibration cart"), ""),
    ("The operator removed a zinc battery from storage. The beacon is powered by a solar panel.",
     audit_reply("none", "the power source of the beacon"), ""),
])
def test_power_source_requires_the_relation_and_the_document_subject(harness, passage, audit, expected):
    harness.fake.structured = Model("zinc battery", audit)
    document = harness.wait_document(harness.upload(pdf_bytes(passage), "Beacon.pdf")["id"])
    comparison = table(harness, [document], ["Power source"])
    start(harness, comparison)
    cell = wait(harness, comparison, finished)["cells"][0]
    assert (cell["value"], cell["status"]) == (expected, "found" if expected else "not_found")


def test_bh02_wrong_units_are_refused_even_if_the_model_would_agree(harness):
    cell, model, _ = one_cell(harness, SHARE, "Mass", "70 percent of the mass and energy in the universe", audit_reply("none"))
    assert (cell["status"], cell["value"], model.audits) == ("not_found", "", [])


@pytest.mark.parametrize("audit,reason", [
    (audit_reply("none", "the mass of the telescope"), "extracted"),
    (audit_reply("was only planned or estimated"), "only_planned"),
    (audit_reply("none", "the planned mass of the telescope"), "only_planned"),
    ("not json at all", "relation_unconfirmed"),
])
def test_bh02_model_audit_never_certifies_a_candidate(harness, audit, reason):
    cell, _model, comparison = one_cell(harness, "The telescope has a mass of 11110 kg.", "Mass", "11110 kg", audit)
    assert (cell["status"], cell["value"], cell["verified"], cell["reason"]) == ("found", "11110 kg", False, reason)
    exported = harness.client.get(f"/api/comparisons/{comparison['id']}/export?format=csv").text
    assert ("extracted; review source" if reason == "extracted" else "check") in exported


def test_bh02_a_refused_first_candidate_does_not_stop_the_search(harness, monkeypatch):
    """The checkpoint stopped at the first value whose wording matched; a refused one must not end the search."""
    seen = []

    def reply(body):
        required = body["format"]["required"]
        prompt = body["messages"][-1]["content"]
        if "problem" in required:
            return audit_reply("belongs to something else" if "999 kg" in prompt.split("Value taken:")[1].split("\n")[0] else "none",
                               "the mass of the spacecraft")
        if "others" in required:
            return json.dumps({"others": []})
        seen.append(prompt)
        value = "999 kg" if len(seen) == 1 else "722 kg"
        return json.dumps({"found": value in prompt, "value": value if value in prompt else "", "excerpt": 1})

    harness.fake.structured = reply
    rank = Studio._ranked_passages
    monkeypatch.setattr(Studio, "_ranked_passages", lambda self, *args: sorted(rank(self, *args), key=lambda row: row["page"]))
    pages = (["The visiting probe has a mass of 999 kg.", "Our spacecraft has a mass of 722 kg."]
             + [f"Section {i} describes unrelated operations and scheduling in detail. " * 6 for i in range(10)])
    document = harness.wait_document(harness.upload(pdf_bytes(*pages), "Probe.pdf")["id"])
    comparison = table(harness, [document], ["Mass"])
    start(harness, comparison)
    cell = wait(harness, comparison, finished)["cells"][0]
    assert (cell["value"], cell["verified"], cell["reason"]) == ("722 kg", False, "extracted"), (cell, len(seen))
    assert len(seen) >= 2


def test_bh02_the_labelled_case_files_are_well_formed():
    root = Path(__file__).resolve().parents[1] / "fixtures" / "compare_relations"
    seen = set()
    for name in ("dev.json", "holdout.json"):
        cases = json.loads((root / name).read_text(encoding="utf-8"))["cases"]
        assert any(c["stated"] for c in cases) and any(not c["stated"] for c in cases)
        for case in cases:
            assert case["id"] not in seen and case["value"].split()[0].lower() in case["passage"].lower()
            seen.add(case["id"])


def test_bh02_legacy_verification_is_downgraded_on_read():
    legacy = dict(document_id="doc", field="Mass", status="found", value="999 kg", verified=1, page=1,
                  quote="A different object has a mass of 999 kg.", rects="[]", model="old", reason=None,
                  searched=1, total=1, alternatives="[]")
    cell = Studio._cell(legacy)
    assert (cell["value"], cell["verified"], cell["reason"], cell["quote"]) == (
        legacy["value"], False, "legacy_review", legacy["quote"])
    assert Studio._cell({**legacy, "reason": "manual"})["reason"] == "manual"


def test_bh02_a_plausible_model_audit_of_another_subject_still_needs_review(harness):
    cell, _, comparison = one_cell(harness, "The companion probe has a mass of 450 kg.", "Mass", "450 kg",
                                  audit_reply("none", "the mass of the main spacecraft"))
    assert (cell["status"], cell["value"], cell["reason"], cell["verified"]) == ("found", "450 kg", "extracted", False)
    exported = harness.client.get(f"/api/comparisons/{comparison['id']}/export?format=csv").text
    assert "450 kg" in exported and "review source" in exported


def test_compare_withholds_a_measurement_when_its_source_lacks_a_reported_number(harness):
    cell, _, _ = one_cell(harness, "The capsule has a mass of 450 kg. The gantry is used for loading.", "Mass",
                          "The capsule has a mass of 451 kg.", audit_reply("none", "the mass of the capsule"))
    assert (cell["status"], cell["value"], cell["quote"], cell["verified"]) == ("not_found", "", "", False)
