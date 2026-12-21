"""Offline evaluation on real PDFs plus controlled layout and language probes."""
import argparse
import hashlib
import json
import tempfile
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter

import pymupdf
from starlette.testclient import TestClient

from backend.product.compact import BGE, MINI, Compact
from backend.product.config import AppConfig
from backend.product.server import create_app
from tests.product.conftest import Harness
from tests.product.test_visuals import figure_pdf, regions

PAPER = "bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697"
# Physical PDF pages. Alternative pages are accepted for repeated evidence.
CASES = [
    ("exact", "rocker-bogie suspension", "mars", [3]),
    ("exact", "Triton geysers", "voyager", [4]),
    ("exact", "Voyager Interstellar Mission VIM", "voyager", [5]),
    ("exact", "Scaled Dot-Product Attention", "paper", [4]),
    ("exact", "English constituency parsing", "paper", [10]),
    ("exact", "Galileo Galilei", "hubble", [2]),
    ("paraphrase", "How does an invisible substance affect light from distant galaxies?", "hubble", [6]),
    ("paraphrase", "What lurks at the center of most galaxies?", "hubble", [7]),
    ("paraphrase", "How were planets outside our solar system detected?", "hubble", [5]),
    ("paraphrase", "What struck the gas giant Jupiter?", "hubble", [8]),
    ("paraphrase", "Why was Gale Crater selected for Curiosity?", "mars", [1, 2]),
    ("paraphrase", "How did investigators decide where to land the Martian rover?", "mars", [1, 2]),
    ("paraphrase", "Where did the interstellar probes head after the planets?", "voyager", [4, 5]),
    ("paraphrase", "What were the translation results on German and French?", "paper", [1, 8]),
    ("paraphrase", "Which city hosted the measurements?", "chart", [1]),
    ("layout", "Table 1 maximum path lengths per-layer complexity", "paper", [6]),
    ("layout", "Table 2 training costs BLEU scores", "paper", [8]),
    ("layout", "How did the variations on the architecture compare in Table 3?", "paper", [9]),
    ("layout", "Figure 1 Transformer model architecture", "paper", [3]),
    ("layout", "Figure 2 multi-head attention diagram", "paper", [4]),
    ("layout", "Which operation scales query key dot products before softmax?", "paper", [4]),
    ("layout", "Figure 1 Capacity by year", "chart", [1]),
    ("layout", "Which run had a pressure of 827 kPa?", "lab", [1]),
    ("layout", "What formula gives the kinetic energy for the cart?", "lab", [2]),
    ("same_language", "¿Dónde se guardan las muestras de hielo?", "lab", [3]),
    ("same_language", "Quelle est la température du four?", "lab", [4]),
    ("same_language", "Wie lange dauert die Abkühlung?", "lab", [5]),
    ("same_language", "Onde ficam os sensores de umidade?", "lab", [6]),
    ("cross_language", "Where are the ice samples stored?", "lab", [3]),
    ("cross_language", "How hot is the furnace?", "lab", [4]),
    ("cross_language", "How long does cooling take?", "lab", [5]),
    ("cross_language", "Where are the humidity sensors?", "lab", [6]),
    ("cross_language", "¿Cómo se detecta la materia oscura?", "hubble", [6]),
    ("cross_language", "Comment les galaxies grandissent-elles ?", "hubble", [4]),
    ("cross_language", "Was befindet sich im Zentrum der meisten Galaxien?", "hubble", [7]),
    ("cross_language", "¿Qué año tiene la mayor capacidad en el gráfico?", "chart", [1]),
]
ABSENT = ["Which astronaut landed on Triton?", "What is the CEO's salary?",
          "What vaccine did Voyager transport?", "Who funded the ice sample expedition?"]


def lab():
    with pymupdf.open() as document:
        page = document.new_page()
        for y, row in enumerate([("Run", "Pressure", "Phase"), ("L12", "827 kPa", "Liquid"), ("L14", "123 kPa", "Gas")]):
            for x, value in enumerate(row):
                page.insert_text((60+x*110, 80+y*20), value)
        for text in ["The kinetic energy of the cart is E = (m v^2) / 2. The mass m is measured in kilograms.",
                     "Las muestras de hielo se guardan en el laboratorio de Toledo.",
                     "La température du four est de 420 degrés Celsius.",
                     "Die Abkühlung dauert dreizehn Minuten.",
                     "Os sensores de umidade ficam no telhado da biblioteca."]:
            document.new_page().insert_text((48, 90), text)
        return document.tobytes()


def run(root, args, name, files):
    config = AppConfig.from_environment({}, library_dir=root/"pdf", state_dir=root/"state", temp_dir=root/"tmp",
                                        frontend_dist=root/"dist", ollama_url="http://127.0.0.1:1")
    app = create_app(config)
    s = app.app_state.services
    s.embeddings.semantic.local[name] = Compact(args.encoders, name)
    s.settings.update({"embedding_model": name, "retrieval_mode": "text"})
    with TestClient(app, base_url="http://127.0.0.1:5173") as client:
        h = Harness(client, None, config, app)
        start = perf_counter()
        docs = {}
        for label, (filename, content) in files.items():
            doc = h.wait_document(h.upload(content, filename)["id"], timeout=120)
            assert doc["status"] == "ready" and doc["embedding_model"] == name, (label, doc.get("error_code"))
            docs[label] = doc
        seconds = perf_counter()-start
        catalog = list(docs.values())
        labels = {v["id"]: k for k, v in docs.items()}
        chart = regions(h, docs["chart"]["id"])
        assert {"drawing", "image"} <= {r["kind"] for r in chart}
        for method, model in [("keyword", ""), ("hybrid", name)]:
            delays, scores, absent, details = [], {}, [], []
            for category, query, label, pages in CASES:
                start = perf_counter()
                hits = s.retriever.search([query], catalog, model, 5, balanced=False)
                delays.append((perf_counter()-start)*1000)
                ranked = [(labels[hit.document_id], hit.page) for hit in hits]
                assert all(hit.rects and 1 <= hit.page <= docs[labels[hit.document_id]]["page_count"] for hit in hits)
                rank = next((i for i, (key, page) in enumerate(ranked, 1) if key == label and page in pages), 0)
                details.append({"category": category, "query": query, "rank": rank, "first": ranked[:1]})
                for group in [category, "total"]:
                    counts = scores.setdefault(group, [0, 0, 0])
                    counts[0] += rank == 1
                    counts[1] += rank != 0
                    counts[2] += 1
            for query in ABSENT:
                absent.append(len(s.retriever.search([query], catalog, model, 5, balanced=False)))
            print(json.dumps({"encoder": name, "method": method, "index_s": round(seconds, 3),
                              "pages": sum(d["page_count"] for d in catalog),
                              "passages": sum(d["chunk_count"] for d in catalog),
                              "median_ms": round(median(delays), 2),
                              "p95_ms": round(quantiles(delays, n=20, method="inclusive")[-1], 2),
                              "mrr_at_5": round(sum(1/d["rank"] for d in details if d["rank"])/len(details), 4),
                              "scores": scores, "absent_hits": absent,
                              "details": details}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--encoders", type=Path, default=Path(".local-temp/encoders"))
    parser.add_argument("--paper", type=Path, default=Path(".local-temp/attention.pdf"))
    args = parser.parse_args()
    assert hashlib.sha256(args.paper.read_bytes()).hexdigest() == PAPER
    files = {key: (path.name, path.read_bytes()) for key, path in
             [("paper", args.paper), ("mars", Path("data/pdf/mars-science-laboratory.pdf")),
              ("hubble", Path("data/pdf/highlights_of_hubbles_exploration_of_the_universe.pdf")),
              ("voyager", Path("data/pdf/Voyager Grand Tour PDF.pdf"))]}
    files.update(lab=("Lab.pdf", lab()), chart=("Figures.pdf", figure_pdf()))
    for encoder in [MINI, BGE]:
        with tempfile.TemporaryDirectory(dir=Path(".local-temp").resolve(), ignore_cleanup_errors=True) as folder:
            run(Path(folder), args, encoder, files)
