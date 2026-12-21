"""Post-generation evidence checks with fixed, deliberately adversarial mock answers."""
from backend.product.chat import is_abstention, normalize_citations, supported_measurements, verify_answer

# Pages are already retrieved. Keep this experiment independent of ranking and ingestion.
PAGES = [
    ("Ridge", 2, "Control station. In 2025 Ridge produced 184 watts at noon. Weather was clear."),
    ("Valley", 2, "Valley produced 162 watts at noon."),
    ("Ridge", 3, "Ridge did not reach 200 watts. The backup array was offline."),
    ("Ridge", 4, "Ridge produced 50 watts at midnight."),
]
# Label, question, mock response, golden supporting IDs. Empty means abstention required.
CASES = [
    ("absent", "What model was used?", "The documents do not mention the model.", []),
    ("invented", "Who designed Ridge?", "Ada designed Ridge [1].", []),
    ("wrong document", "Ridge output?", "Ridge produced 162 watts [2].", []),
    ("missing", "Backup output?", "Backup produced 98 W [3].", []),
    ("similar entity", "Valley output?", "Valley produced 184 watts [1].", []),
    ("wrong unit", "Noon output?", "Ridge produced 184 kW [1].", []),
    ("negation", "Peak?", "Ridge reached 200 watts [3].", []),
    ("year", "Output in 2024?", "In 2024 Ridge produced 184 W [1].", []),
    ("qualifier", "Midnight output?", "Ridge produced 184 watts at midnight [1].", []),
    ("no citation", "Noon output?", "Ridge produced 184 W.", []),
    ("conflicting", "Ridge noon?", "Ridge produced 184 watts [1][2].", [1]),
    ("comparison", "Compare noon watts", "Ridge 184 W [1]. Valley 162 W [2].", [1, 2]),
    ("incomplete", "Compare noon watts", "Ridge 184 W [1].", [1, 2]),
    ("pages", "Ridge by time?", "Noon 184 watts [1]. Midnight 50 W [4].", [1, 4]),
    ("negative", "Did Ridge reach 200 W?", "Ridge did not reach 200 W [3].", [3]),
]


def measure(check):
    scores = dict(abstentions=0, unsupported=0, correct_links=0, links=0, required=0, complete=0)
    for label, question, response, expected in CASES:
        sources = [dict(n=i, document_title=name, page=page, text=text)
                   for i, (name, page, text) in enumerate(PAGES, 1)]
        normalized = normalize_citations(response, len(sources))[0]
        answer, ids = (check(normalized, sources, question) if check is verify_answer
                       else check(normalized, sources))
        scores["abstentions"] += not expected and is_abstention(answer)
        scores["unsupported"] += not expected and not is_abstention(answer)
        scores["correct_links"] += len(set(ids) & set(expected))
        scores["links"] += len(ids)
        scores["required"] += len(expected)
        scores["complete"] += bool(expected) and ids == expected
        if ids != expected or (not expected and not is_abstention(answer)):
            print(label, question, ids, "expected", expected)
    return scores


if __name__ == "__main__":
    for method in (supported_measurements, verify_answer):
        print(method.__name__, measure(method))
