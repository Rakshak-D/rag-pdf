"""Load the shared research benchmark without loading the RAG runtime."""
import json
from pathlib import Path

BENCHMARK_VERSION = "3"


def load_research_benchmark():
    path = Path(__file__).with_name(f"research-benchmark-v{BENCHMARK_VERSION}.json")
    suite = json.loads(path.read_text(encoding="utf-8"))
    if suite["benchmark_version"] != BENCHMARK_VERSION:
        raise ValueError("research benchmark version mismatch")
    return suite["cases"]
