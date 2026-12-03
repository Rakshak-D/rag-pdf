"""How one comparison cell is read from one document.

Measured with gemma4:e2b on 36 questions with known answers over three 14-page reports
(docs/product/INTELLIGENCE-REPORT.md, "Compare"). Retrieval was rarely the problem: 22 of 25 stated
facts were already in the top six passages, yet reading six at once the model missed many of them,
and reading twelve was worse. What helped, without inventing any value for the 11 facts the reports
do not state:

1. read the best passages two at a time and stop at the first value the passage's wording supports;
2. only if that finds nothing, read the best six once more with thinking on;
3. for a measured value (a cost, date or count), one more pass that looks for a *different* value
   stated for the same thing.

The reader can then ask for one cell to be searched through every passage of the document.
"""

from __future__ import annotations

import re
from typing import Any


FIRST_PASS = 8          # passages read two at a time
WINDOW = 2
THINKING_PASS = 6
#: A bound on "search the whole document": 80 passages is 40 short model calls.
MAX_THOROUGH = 80

_LIST_FIELD = re.compile(r"(?i)\b(authors|recommendations|findings|limitations|methods|caveats|instruments|objectives|conclusions|risks|results|dates)\b")
_MEASURE_FIELD = re.compile(r"(?i)\b(cost|budget|price|funding amount|date|year|mass|weight|number|size|count|total|altitude|distance|power|"
                            r"duration|period|rate|percentage|pages|temperature|speed)\b")
_DATE_FIELD = re.compile(r"(?i)\b(date|year|dates|when)\b")
_DATE_VALUE = re.compile(r"(?i)\d|\b(january|february|march|april|may|june|july|august|september|october|november|december)\b")
#: Fields about pictures cannot be answered from the text of a page.
_PICTURE_FIELD = re.compile(r"(?i)^\s*(?:(?:number|count|list) of\s+)?(?:images?|figures?|pictures?|photos?|photographs?|illustrations?|diagrams?|"
                            r"charts?|graphs?|visuals?)(?:\s+(?:shown|used|included))?\s*\??$")
_AUTHOR_FIELD = re.compile(r"(?i)^\s*(?:authors?|written by|author\(s\))\s*\??$")
_QUANTITY_FIELD = re.compile(r"(?i)\b(cost|budget|price|mass|weight|number of|sample size|count|altitude|distance|percentage|temperature|speed)\b")
_QUANTITY_VALUE = re.compile(r"(?i)\d|\b(none|no|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|dozen|hundred|thousand|million|billion|half)\b")
_NAMING_FIELD = re.compile(r"(?i)\b(title|topic|subject|name|mission|programme|program|project|about|focus)\b")
# Some fields are about a role. A name or sentence being in a passage says nothing about the role, so
# the passage has to state it. Found on the NASA sheets: instrument investigators and the author of a
# cited book were reported as the document's authors, and findings as its recommendations.
_BYLINE = re.compile(r"(?:\bBy\s+|(?i:\b(?:written|prepared|authored|compiled|edited|reported)\s+by)\s+|(?i:\bauthors?\s*[:\-–—])\s*)")
_BYLINE_REACH = 160
_RECOMMENDS = re.compile(r"(?i)\b(?:recommend\w*|should|must|ought\s+to|advis\w+|we\s+(?:propose|suggest|urge)|it\s+is\s+(?:proposed|suggested))\b")
_RECOMMENDATION_FIELD = re.compile(r"(?i)\brecommendations?\b")
_NUMBER = re.compile(r"\d+(?:[.]\d+)?")

LIST_NOTE = " If the excerpts give several, give all of them, separated by semicolons."

OTHER_SCHEMA = {"type": "object", "properties": {"others": {"type": "array", "items": {"type": "object", "properties": {
    "sentence": {"type": "string"}, "excerpt": {"type": "integer"}, "value": {"type": "string"}, "same_thing": {"type": "boolean"}},
    "required": ["sentence", "excerpt", "value", "same_thing"]}}}, "required": ["others"]}
OTHER_SYSTEM = ("One value was already extracted for a field. Look for a DIFFERENT value that the excerpts give for exactly the same field "
                "of the same thing: for example an earlier estimate and a final figure. A value for a part, another item, a related "
                "quantity or another event is not the same thing. Usually there is none: then return an empty list.")


def is_list_field(field: str) -> bool:
    return bool(_LIST_FIELD.search(field))


def is_measure_field(field: str) -> bool:
    return bool(_MEASURE_FIELD.search(field)) and not is_list_field(field)


def is_picture_field(field: str) -> bool:
    return bool(_PICTURE_FIELD.match(field))


def is_author_field(field: str) -> bool:
    return bool(_AUTHOR_FIELD.match(field))


def numbers(text: str) -> set[str]:
    """The numbers written in a text, with thousands separators removed."""
    return set(_NUMBER.findall(re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)))


def check_form(field: str, value: str, passage: str) -> str | None:
    """Why a value whose words are supported still needs checking: a figure the passage does not print,
    or a date field answered with something that is not a date."""
    if numbers(value) - numbers(passage):
        return "number_mismatch"
    if _DATE_FIELD.search(field) and not is_list_field(field) and not _DATE_VALUE.search(value):
        return "not_a_date"
    if _QUANTITY_FIELD.search(field) and not _QUANTITY_VALUE.search(value):
        return "not_a_quantity"
    return None


def repeats_title(field: str, value: str, title: str) -> bool:
    """The "value" is only the document's own subject name (asked for a launch vehicle, answering with the
    spacecraft in the title): every passage supports those words, so their presence shows nothing."""
    words = {w for w in re.findall(r"\w+", value.casefold()) if len(w) > 2}
    return bool(words) and not _NAMING_FIELD.search(field) and words <= set(re.findall(r"\w+", title.casefold()))


def has_role_rule(field: str) -> bool:
    return is_author_field(field) or bool(_RECOMMENDATION_FIELD.search(field))


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", text.casefold()) if len(w) > 2]


def _after_byline(item: str, passage: str) -> bool:
    name = _words(item)[:2]
    if not name:
        return False
    flat = " ".join(passage.split())
    return any(all(word in _words(flat[match.end(): match.end() + _BYLINE_REACH]) for word in name)
               for match in _BYLINE.finditer(flat))


def _in_a_recommending_sentence(item: str, passage: str) -> bool:
    words = set(_words(item))
    if not words:
        return False
    best_share, recommends = 0.0, False
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(passage.split())):
        share = len(words & set(_words(sentence))) / len(words)
        if share > best_share or (share == best_share and not recommends):
            best_share, recommends = share, bool(_RECOMMENDS.search(sentence))
    return best_share >= 0.4 and recommends


def stated_in_role(field: str, value: str, passages: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None]:
    """The parts of a value that a passage states *in the role the field asks about*, and the passage
    stating the first of them. An empty value means none of it does."""
    author = is_author_field(field)
    separator = r"\s*;\s*|\s*,\s*|\s+and\s+|\s*&\s*" if author else r"\s*;\s*"
    check = _after_byline if author else _in_a_recommending_sentence
    kept: list[str] = []
    evidence: dict[str, Any] | None = None
    for item in re.split(separator, value):
        source = next((passage for passage in passages if check(item, passage["text"])), None)
        if source is not None:
            kept.append(item.strip(" ."))
            evidence = evidence or source
    return ("; " if not author else ", ").join(kept), evidence


def other_values(data: dict[str, Any], first: str, passages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The different values the model reported that can be checked: literally in the cited passage."""
    result: list[dict[str, Any]] = []
    entries = data.get("others")
    for item in entries[:4] if isinstance(entries, list) else []:
        if not isinstance(item, dict) or item.get("same_thing") is not True:
            continue
        value, index = " ".join(str(item.get("value", "")).split())[:200], item.get("excerpt")
        if not isinstance(index, int) or isinstance(index, bool) or not 1 <= index <= len(passages):
            continue
        passage = passages[index - 1]
        found = numbers(value)
        if not found or found & numbers(first) or not found <= numbers(passage["text"]):
            continue
        if all(numbers(other["value"]) != found for other in result):
            result.append({"value": value, "page": passage["page"], "quote": passage["text"], "rects": passage["rects"]})
    return result
