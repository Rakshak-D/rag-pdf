from backend.product.chat import is_abstention, verify_answer
from scripts.evidence_qualification import measure


def test_measurement_guard():
    # Non-numeric claims and missing comparisons are measured separately.
    scores = measure(verify_answer)
    assert scores["abstentions"] >= 9
    assert scores["correct_links"] == 7
    assert scores["links"] <= 8


def test_repeated_marker_needs_support_in_each_segment():
    sources = [dict(n=1, text="At noon it reached 184 W. Other equipment ran normally.")]
    answer, ids = verify_answer("At noon 184 W [1]. Midnight 184 W [1].", sources)
    assert is_abstention(answer) and not ids
    answer, ids = verify_answer("At noon 184 W [1].", sources)
    assert ids == [1] and sources[0]["text"] == "At noon it reached 184 W."
