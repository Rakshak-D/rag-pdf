# Retrieval and evidence evaluation

Run on 21 December 2026 on one Windows x64 laptop with already installed CPU encoders. All source documents and queries were local. No inference API was used.

## Page retrieval

The [evaluation script](../../scripts/retrieval_qualification.py) uses three NASA publications, [Attention Is All You Need](https://arxiv.org/pdf/1706.03762) and two generated PDFs with numerical, multilingual, table and figure examples. Across six PDFs there were 53 physical pages and 109 indexed passages. The script asserts valid physical page numbers and nonempty source rectangles. That check alone cannot measure pixel alignment.

The 36 answerable queries include direct wording and paraphrases. Each declares a document and one or more accepted physical pages. Recall@5 here is the fraction with any accepted page in the first five passages. MRR@5 averages the reciprocal of the first accepted rank, assigning zero to misses. Each query ran once per configuration. Timing includes retrieval, excludes answer generation and uses the inclusive 95th percentile.

| Method | Rank 1 | Recall@5 | MRR@5 | Median / p95 ms | Ingest and index s |
|---|---:|---:|---:|---:|---:|
| Keyword on MiniLM corpus | 27 | 29/36 (80.6%) | .7708 | 0.65 / 2.47 | Shared |
| Keyword + MiniLM L6 v2 | 25 | 32/36 (88.9%) | .7694 | 4.23 / 6.77 | 6.987 |
| Keyword + BGE small English v1.5 | 26 | 31/36 (86.1%) | .7778 | 10.18 / 13.20 | 15.120 |

A second keyword run on the BGE corpus gave the same ranks and 0.92 / 2.68 ms. Both hybrid configurations returned candidates for all four absent-answer questions. Keyword returned candidates for three. There is no stand-alone keyword indexing measurement. No result establishes superiority on unseen data. Different hardware, process load, language or question selection may change these results. A separate packaged MiniLM engine probe measured 315.5 MiB peak working set, excluding WebView and child processes. That probe uses a different small fixture.

## Evidence after generation

[Fixed mock answers](../../scripts/evidence_qualification.py) hold page selection constant. The same 15 answers went through the original marker filter, the sentence check at 9e0b112 and the current check. Ten require abstention. Five have gold citations, including multi-page and incomplete comparisons. Wrong sources, dates, units, qualifiers, contradictions and missing values were deliberately injected.

| Metric | Marker filter | 9e0b112 | Current |
|---|---:|---:|---:|
| Correct abstentions | 1/10 | 9/10 | 10/10 |
| Unsupported answers retained | 9/10 | 1/10 | 0/10 |
| Correct cited IDs / all cited IDs | 7/13 | 7/8 | 8/8 |
| Expected citation IDs covered | 7/8 | 7/8 | 8/8 |
| Answerable cases with all expected citations | 4/5 | 4/5 | 5/5 |

The desktop check now rejects the invented designer and completes the missing comparison with a labelled quotation from the supplied passages. It declines to select between competing quotations. It recognizes a limited set of English role verbs and qualifiers. It cannot establish arbitrary factual entailment or ensure every citation on the right page supports a claim. Its rules cover selected explicit units in text answers and can reject a valid paraphrase. These are regression tests of postprocessing, not a measure of model accuracy or general entailment. Separately, Android instrumentation supplied both surveys and a mock that returned only 184 W. The app added an explicitly labelled Valley excerpt for 162 W. When it cannot isolate one matching quotation it reports the incomplete comparison.

## Reproduce

Install the [test environment](product-pr-ci.md) and compact dependencies. Obtain the three pinned NASA PDFs using the fixture step in [product CI](../../.github/workflows/product-pr-ci.yml). Supply a local copy of the paper with the hash in the script. Use the application's installed encoder directories under a common parent. The evaluator does not fetch weights.

```sh
python -m scripts.retrieval_qualification --paper path/to/paper.pdf --encoders path/to/encoders
python -m scripts.evidence_qualification
python -m pytest -q tests/product/test_evidence_gate.py
python -m scripts.desktop_probe path/to/portable --encoders path/to/encoders
```

The first command emits per-query ranks and categories as JSON lines. The last requires Windows, a free loopback port 5197 and the extracted package. Run timings without other builds or emulators.
