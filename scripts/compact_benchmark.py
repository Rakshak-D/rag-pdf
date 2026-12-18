"""Small reproducible retrieval smoke benchmark. Explicitly install model files first."""
import argparse
import json
from pathlib import Path
from statistics import median
import time

import numpy as np
import psutil

from backend.product.compact import Compact, MODELS, BGE

CASES = [
    ("The rover's radioisotope generator supplies 184 watts.", "How does the vehicle get electricity?", "184 watts"),
    ("The observatory tracks stars using three gyroscopes.", "What keeps the telescope pointed?", "gyroscopes"),
    ("The antenna relays messages from orbit to Earth.", "How do we communicate with the spacecraft?", "antenna"),
    ("The thermal shield protects during atmospheric entry.", "What prevents overheating on descent?", "atmospheric entry"),
    ("Spectroscopy identified oxygen and nitrogen in the sample.", "Which gases were detected?", "spectroscopy"),
    ("The launch was postponed because of severe winds.", "Why was takeoff delayed?", "severe winds"),
    ("Backups are encrypted using AES-256.", "How are archived files secured?", "AES-256"),
    ("The vaccine must be refrigerated between two and eight degrees.", "How cold should storage be?", "refrigerated"),
    ("Water evaporates as heat increases.", "When does liquid become vapor?", "evaporates"),
    ("Mars has two moons named Phobos and Deimos.", "Which satellites circle the red planet?", "Phobos"),
    ("The railway station closes at midnight.", "When can I no longer catch a train?", "midnight"),
    ("The red fox hunts rodents at night.", "What does the animal eat?", "rodents"),
]


def run(folder, name):
    process = psutil.Process()
    before = process.memory_info().rss
    encoder = Compact(folder, name)
    start = time.perf_counter()
    vectors = np.array(encoder.embed(name, [row[0] for row in CASES]))
    elapsed = time.perf_counter() - start
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    delays = []
    hits = [0, 0, 0]
    for i, row in enumerate(CASES):
        for k, query in enumerate(row[1:]):
            if name == BGE:
                query = "Represent this sentence for searching relevant passages: " + query
            start = time.perf_counter()
            vector = encoder.embed(name, [query])[0]
            scores = vectors @ vector
            delays.append((time.perf_counter() - start)*1000)
            hits[k] += int(np.argmax(scores) == i)
    for i, query in [(9, "¿Cuántas lunas tiene Marte?"), (10, "Quand ferme la gare ?"), (8, "Wasser verdampft")]:
        if name == BGE:
            query = "Represent this sentence for searching relevant passages: " + query
        hits[2] += int(np.argmax(vectors @ encoder.embed(name, [query])[0]) == i)
    print(json.dumps(dict(model=name, recall_at_1=hits, totals=[12,12,3], median_query_ms=median(delays),
                          rss_delta=process.memory_info().rss-before, load_and_index_s=elapsed)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("name", choices=MODELS)
    args = parser.parse_args()
    run(args.folder, args.name)
