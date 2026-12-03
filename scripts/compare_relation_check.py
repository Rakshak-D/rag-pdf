"""Measure Compare's relationship check against labelled cases, with the installed Ollama model.

    python scripts/compare_relation_check.py tests/fixtures/compare_relations/holdout.json [--model gemma4:e2b] [--out report.json]

Runs the product's own rules and prompt (backend/product/verification.py): units first, then the model
audit. A case is "verified" only if both pass. Needs Ollama on 127.0.0.1:11434.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.product import extraction, thinking, verification  # noqa: E402


def audit(model: str, case: dict, context: int) -> str:
    body = {"model": model, "stream": False, "think": True, "format": verification.SCHEMA, "keep_alive": "5m",
            "options": {"temperature": 0.0, "num_ctx": context, "num_predict": 400 + thinking.BUDGET},
            "messages": [{"role": "system", "content": verification.SYSTEM},
                         {"role": "user", "content": verification.prompt(case["title"], case["field"], case["value"], case["passage"])}]}
    request = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        text = json.load(response)["message"]["content"]
    try:
        return verification.verdict(case["field"], json.loads(text))
    except ValueError:
        return "unclear"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("cases")
    parser.add_argument("--model", default="gemma4:e2b")
    parser.add_argument("--ctx", type=int, default=4096, help="model context window (the application's default setting)")
    parser.add_argument("--out")
    args = parser.parse_args()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))["cases"]
    rows, started = [], time.perf_counter()
    for case in cases:
        outcome = "refused (units)" if verification.wrong_units(case["field"], case["value"]) else audit(args.model, case, args.ctx)
        if outcome == "confirmed" and extraction.is_measure_field(case["field"]) and verification.several_values(case["value"]):
            outcome = "unclear"
        rows.append({"id": case["id"], "field": case["field"], "value": case["value"], "stated": case["stated"], "outcome": outcome})
    true = [r for r in rows if r["stated"]]
    false = [r for r in rows if not r["stated"]]
    summary = {
        "cases": args.cases, "model": args.model, "seconds_per_case": round((time.perf_counter() - started) / len(rows), 1),
        "true_values": len(true), "true_verified": sum(r["outcome"] == "confirmed" for r in true),
        "true_sent_to_review": sum(r["outcome"] in ("planned", "unclear") for r in true),
        "true_dropped": sum(r["outcome"].startswith("refused") for r in true),
        "false_values": len(false), "false_verified": sum(r["outcome"] == "confirmed" for r in false),
        "false_sent_to_review": sum(r["outcome"] in ("planned", "unclear") for r in false),
        "false_dropped": sum(r["outcome"].startswith("refused") for r in false),
    }
    print(json.dumps(summary, indent=1))
    for r in rows:
        if (r["outcome"] == "confirmed") != r["stated"]:
            print(f"  {r['id']} {'true value not verified' if r['stated'] else 'FALSE VALUE VERIFIED'}: {r['field']} = {r['value']} ({r['outcome']})")
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
