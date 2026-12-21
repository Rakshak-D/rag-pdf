from backend.product.chat import is_abstention, verify_answer
from scripts.evidence_qualification import measure


def test_measurement_guard():
    scores = measure(verify_answer)
    assert scores["abstentions"] == 10
    assert scores["correct_links"] == scores["required"] == 8
    assert scores["links"] == 8
    assert scores["complete"] == 5


def test_repeated_marker_needs_support_in_each_segment():
    sources = [dict(n=1, text="At noon it reached 184 W. Other equipment ran normally.")]
    answer, ids = verify_answer("At noon 184 W [1]. Midnight 184 W [1].", sources)
    assert is_abstention(answer) and not ids
    answer, ids = verify_answer("At noon 184 W [1].", sources)
    assert ids == [1] and sources[0]["text"] == "At noon it reached 184 W."


def test_named_attributions_in_both_directions():
    for claim in ("Ada designed Ridge [1].", "Ridge was designed by Ada [1]."):
        for body in ("Ada designed Ridge.", "Ridge was designed by Ada."):
            assert verify_answer(claim, [dict(n=1, text=body)]) == (claim, [1])
        for body in ("Ada designed Valley. Lin designed Ridge.", "Ridge received an award from Ada.",
                     "Ada did not design Ridge.", "Ridge was designed by Lin."):
            result, ids = verify_answer(claim, [dict(n=1, text=body)])
            assert not ids and is_abstention(result)


def test_subject_and_time_must_align():
    for claim in ("Summit produced 184 W [1].", "Ridge produced 184 W in the evening [1]."):
        answer, ids = verify_answer(claim, [dict(n=1, text="Ridge produced 184 watts at noon.")])
        assert not ids and is_abstention(answer)


def test_comparison_requires_unambiguous_safe_evidence():
    for other in ("Noon output was 19 kW.", "At noon 120 W. At noon 151 W.",
                  "At noon 120 W [1].", "At noon it did not produce 120 W.", "Morning output was 100 W."):
        rows = [dict(n=1, text="Ridge 184 W at noon.", document_title="Ridge"),
                dict(n=2, text=other, document_title="Valley")]
        result, ids = verify_answer("Ridge 184 W [1].", rows, "Compare noon watts")
        assert ids == [1] and "Comparison incomplete" in result and other not in result


def test_completion_preserves_document_id_and_original_quote():
    rows = [dict(n=1, document_id="r", document_title="Survey", text="Ridge produced 184 watts at noon."),
            dict(n=2, document_id="v", document_title="Survey", text="Notes. Valley reached 162 W at noon.")]
    result, ids = verify_answer("Ridge 184 W [1].", rows, "Compare noon watts")
    assert ids == [1, 2] and "Source excerpt" in result and "162 W at noon.” [2]" in result
    assert rows[1]["text"] == "Valley reached 162 W at noon."


def test_grounded_comparison_in_streamed_reply(harness):
    from tests.product.conftest import pdf_bytes
    from tests.product.test_intelligence import ask, conversation

    ids = [harness.wait_document(harness.upload(pdf_bytes(f"{site} recorded {output} watts at noon."),
                                              site + ".pdf")["id"])["id"]
           for site, output in (("Ridge", 184), ("Valley", 162))]
    chat = conversation(harness, document_ids=ids)
    harness.fake.answer = "Ridge recorded 184 watts at noon [1][2]."
    message = ask(harness, chat, "Compare noon watts")[-1]["message"]
    assert "Source excerpt" in message["content"] and "162 watts" in message["content"]
    assert {s["document_id"] for s in message["sources"] if s["cited"]} == set(ids)


def test_pooled_citations_cannot_swap_two_measurements():
    rows = [dict(n=1, document_title="Ridge", text="Ridge produced 184 W at noon."),
            dict(n=2, document_title="Valley", text="Valley reached 162 W at noon.")]
    assert verify_answer("Ridge 184 W and Valley 162 W [1][2].", rows)[1] == [1, 2]
    answer, ids = verify_answer("Ridge 162 W and Valley 184 W [1][2].", rows)
    assert not ids and is_abstention(answer)
