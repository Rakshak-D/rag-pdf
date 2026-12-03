"""Whether a passage really states a field about a document's subject.

Wording is not enough: a passage can contain every word of a value while the value belongs to a part
of the subject, to something else the page mentions, is a different property, or was only planned.
These checks rank or reject extraction candidates. They do not certify a value:

1. **Units.** A value measured in units of another kind cannot answer a measured field (a percentage
   is not a mass). This needs no model.
2. **Audit.** The model is shown the sentence around the value and must say what the value actually
   describes, then name which of four common mistakes applies, or none. Naming the mistake works far
   better with a small model than asking yes or no.
3. **The description must name what was asked.** The model's description is much steadier than its
   verdict: asked about "Power source", it described "dark energy" as "the cause of the universe's
   accelerated expansion" and still sometimes answered "none". So the audit accepts a candidate only if the
   description names the field's property (narrative fields such as a finding are exempt, because a
   right description of them gives the finding, not the word). Otherwise it is kept for review.
4. **Plans.** If the description says the value was planned or expected, it is kept for review.
5. **One value.** A measured field answered with several figures run together is kept for review.

Measured with gemma4:e2b on tests/fixtures/compare_relations (docs/product/BUG-HUNT.md, BH-02). The
check is a model's judgement and can be wrong in both directions.
"""

from __future__ import annotations

import re
from typing import Any


SCHEMA = {"type": "object", "properties": {"describes": {"type": "string"}, "problem": {"type": "string", "enum": [
    "none", "belongs to one part, item or subgroup", "belongs to something else", "is a different property",
    "was only planned or estimated"]}}, "required": ["describes", "problem"]}

SYSTEM = (
    "A value was taken from a passage to fill one field about the subject of a document. Mistakes of four kinds are common: the "
    "value belongs to one part, item or subgroup rather than the whole subject; it belongs to something else that the passage "
    "also mentions; it is a different property that merely looks similar; or it was only planned and may not have happened. "
    "First write what the value actually describes, as 'the ... of ...'. Then name the mistake, or 'none' if the value is "
    "right, including when the passage uses other words for the field or another name for the subject.")

#: The audit's verdicts that mean the passage does not state this field about this subject.
REFUSED = frozenset({"belongs to one part, item or subgroup", "belongs to something else", "is a different property"})
PLANNED = "was only planned or estimated"

_NUMBER_WORD = (r"(?:\d[\d.,]*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|"
                r"sixty|seventy|eighty|ninety|hundred|thousand|million|billion|half)")


def _after_number(units: str) -> re.Pattern[str]:
    """A unit written after a number, allowing "x 10^27" and a magnitude word in between."""
    return re.compile(rf"(?i){_NUMBER_WORD}(?:\s*(?:[x×]\s*10\s*\^?\s*-?\d+|thousand|million|billion|trillion))?[\s-]*(?:{units})(?![a-z])")


#: Units by the kind of quantity they measure. "pounds" is both money and weight, so it is in both.
_UNITS: dict[str, re.Pattern[str]] = {
    "share": _after_number(r"%|percent|per\s*cent|times\s+as\s+\w+\s+as"),
    "mass": _after_number(r"kg|kilo(?:gram(?:me)?s?)?|g|grams?|mg|tonnes?|tons?|metric\s+tons?|lbs?|pounds?|ounces?|(?:solar|earth)\s+masses|kilotons?"),
    "money": re.compile(r"(?i)[$€£¥₹]|\b(?:dollars?|euros?|pounds?|usd|eur|gbp|inr|rupees?|yen|francs?|cents?|pence)\b"),
    "length": _after_number(r"mm|cm|m|km|met(?:er|re)s?|kilomet(?:er|re)s?|centimet(?:er|re)s?|millimet(?:er|re)s?|miles?|feet|foot|ft|"
                            r"inch(?:es)?|yards?|nautical\s+miles?|light[- ]years?|au|astronomical\s+units?|fathoms?"),
    "area": re.compile(r"(?i)\bsquare\s+(?:met(?:er|re)s?|kilomet(?:er|re)s?|feet|miles?)\b|\b(?:hectares?|acres?)\b|[mt]²|\b(?:m2|km2)\b"),
    "power": _after_number(r"w|kw|mw|gw|watts?|kilowatts?|megawatts?|gigawatts?|horsepower|hp"),
    "temperature": re.compile(r"(?i)°\s*[cf]?|\b(?:degrees?|celsius|fahrenheit|kelvin)\b"),
}

#: Which kind of unit a field's own words ask for.
_ASKS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("share", re.compile(r"(?i)\b(?:percentage|percent|share|proportion|fraction|ratio)\b")),
    ("power", re.compile(r"(?i)\b(?:wattage|electrical\s+power|power\s+(?:consumption|output|rating|draw)|(?:peak|rated)\b.*\bpower)\b")),
    ("money", re.compile(r"(?i)\b(?:cost|price|budget|premium|income|revenue|expenditure)\b")),
    ("temperature", re.compile(r"(?i)\btemperature\b")),
    ("area", re.compile(r"(?i)\barea\b")),
    ("mass", re.compile(r"(?i)\b(?:mass|weight)\b")),
    ("length", re.compile(r"(?i)\b(?:altitude|distance|diameter|height|width|depth|radius)\b")),
)


def wrong_units(field: str, value: str) -> bool:
    """The value is written in units of another kind than the field asks for, and in none of that kind.
    Only positive evidence counts: a value with no recognised unit is left to the audit."""
    asked = next((kind for kind, pattern in _ASKS if pattern.search(field)), None)
    if asked is None:
        return False
    # "m²" and "square metres" are areas, not lengths.
    areas = _UNITS["area"].search(value) is not None
    found = {kind for kind, pattern in _UNITS.items() if pattern.search(value)}
    if areas:
        found.discard("length")
    return bool(found) and asked not in found


def statement(value: str, passage: str, limit: int = 900) -> str:
    """The sentence of the passage that best carries the value, with the one before it (for "it" and
    "the project"); long list values keep up to three sentences."""
    flat = " ".join(passage.split())
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“‘(0-9])", flat)
    if len(flat) <= 420 or len(sentences) == 1:
        return flat[:limit]
    words = lambda text: set(re.findall(r"[a-z0-9]+", re.sub(r"(?<=\d),(?=\d{3})", "", text.casefold())))  # noqa: E731
    wanted = {word for word in words(value) if len(word) > 2 or word.isdigit()}
    parts = [part for part in re.split(r";", value) if part.strip()]
    ranked = sorted(range(len(sentences)), key=lambda i: (-len(wanted & words(sentences[i])), i))
    chosen: set[int] = set()
    for index in ranked[:min(3, max(1, len(parts)))]:
        if index == ranked[0] or wanted & words(sentences[index]):
            chosen.update({index, max(0, index - 1)})
    return " ".join(sentences[i] for i in sorted(chosen))[:limit]


def prompt(title: str, field: str, value: str, passage: str) -> str:
    return f"Document: “{title}”\nField: {field}\nValue taken: {value}\nPassage: {statement(value, passage)}"


_PLAN_WORDS = re.compile(r"(?i)\b(planned|proposed|forecast|projected|intended|scheduled|expected|estimated|targeted?)\b")

_POWER_SOURCE = re.compile(r"\b(?:power source|source of (?:electrical )?power|energy source|fuel source)\b", re.I)
_POWER_RELATION = re.compile(
    r"\b(?:power(?:ed|s|ing)\s+(?:by|the|its|a)|(?:suppl(?:y|ies)|provides?|generates?)\s+(?:\w+\s+){0,4}"
    r"(?:power|electricity)|(?:power|electricity)\s+(?:comes|is supplied|is provided|is generated)\s+(?:by|from)|"
    r"power source|source of (?:electrical )?power|energy source|fuel source)\b", re.I)


def asks_power_source(field: str) -> bool:
    return _POWER_SOURCE.search(field) is not None


def states_power_source(value: str, passage: str) -> bool:
    """Keep the claimed source and the power relationship in the same sentence."""
    flat = " ".join(passage.split())
    normalized = " ".join(value.casefold().split())
    return bool(normalized) and any(
        normalized in sentence.casefold() and _POWER_RELATION.search(sentence)
        for sentence in re.split(r"(?<=[.!?;])\s+", flat)
    )


#: Fields answered by an account, not by a named property: a right description of the value says
#: what happened or what was found, and need not repeat the field's own word.
_NARRATIVE = re.compile(r"(?i)\b(finding|findings|result|results|conclusion|conclusions|recommendations?|limitations?|caveats?|"
                        r"summary|topic|subject|question|objectives?|purpose|aim|reason|reasons|cause|causes|outcome|methods?|about)\b")
#: Words of a field that say how it is asked, not what it asks for.
_ASKING = frozenset({"the", "and", "for", "per", "total", "main", "key", "of", "number"})


def names_field(field: str, describes: str) -> bool:
    """Whether a description uses a word of the field (or its inflection: "launched" for "Launch")."""
    words = lambda text: [word for word in re.findall(r"[a-z]+", text.casefold()) if len(word) > 2]  # noqa: E731
    wanted = [word for word in words(field) if word not in _ASKING] or words(field)
    if not wanted:
        return True  # a field with no word to look for (a symbol or a number) cannot be held to this
    have = words(describes)
    return any(other == word or (len(word) >= 4 and other[:4] == word[:4]) for word in wanted for other in have)


def several_values(value: str) -> bool:
    """Several statements or figures run together where one value is expected. A range ("2 to 8",
    "April 2016 until October 2021") or one value repeated in another unit in brackets is one value."""
    plain = re.sub(r"\([^)]*\)", " ", re.sub(r"(?<=\d),(?=\d{3}\b)", "", value))
    if ";" in plain or re.search(r"(?i)\brespectively\b", plain) or re.search(r"[.!?]\s+[A-Z]", plain):
        return True
    joined = re.search(r"(?i)\d[^;]*?\b(?:and|or)\b\s+(?:(?:over|about|almost|nearly|more than|up to)\s+)?\d", plain)
    return joined is not None and re.search(r"(?i)\bbetween\b", plain) is None


def verdict(field: str, data: dict[str, Any]) -> str:
    """"confirmed", "refused", "planned" (kept for review) or "unclear" for a reply that cannot be read."""
    problem, describes = data.get("problem"), str(data.get("describes", ""))
    if problem in REFUSED:
        return "refused"
    if problem not in ("none", PLANNED):
        return "unclear"
    planned = problem == PLANNED or _PLAN_WORDS.search(describes) is not None
    # A field that asks for a plan, design figure or estimate is answered by one.
    if planned and not re.search(r"(?i)\b(planned|design|expected|estimate[d]?|target|forecast|proposed|schedule[d]?)\b", field):
        return "planned"
    return "confirmed" if _NARRATIVE.search(field) or names_field(field, describes) else "unclear"
