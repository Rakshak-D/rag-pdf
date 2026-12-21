"""Conversations: one chat that can be general or grounded in attached documents.

A conversation's attached documents decide how each question is answered:

* no documents attached: a general answer, labelled as not from documents;
* documents attached: passages are retrieved from those documents only, the
  model is told to answer from them with numbered citations and to say when
  they do not contain the answer. If none of the attached documents can be
  searched yet, no ungrounded answer is substituted.

Answers stream to the client. If the client stops or disconnects, generation
is cancelled and the partial answer is kept, marked as stopped.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
import logging
import re
import secrets
from typing import Any

from starlette.concurrency import run_in_threadpool

from . import evidence, figures, thinking
from .db import Database, dumps, loads, now
from .library import DOCUMENT_COLUMNS, LibraryError, public_document, valid_document_id
from .generation import Generation
from .memory import Memory
from .ollama import OllamaClient, OllamaError
from .picture_search import PictureSearch
from .retrieval import _STOPWORDS, Hit, Retriever
from .embedding import CROP_SIDE, active_model
from .settings import Settings, SettingsStore, pick_chat_model
from .visuals import (CHECK_IMAGE, CHECK_PROMPT, MODEL_SIDE, VisionChecks, Visuals, clean_shape, passes_check, shape_bounds,
                      vision_candidates)


log = logging.getLogger("rag_pdf.chat")


MAX_QUESTION_CHARS = 8000
MAX_HISTORY_MESSAGES = 8
MAX_ATTACHED_DOCUMENTS = 20
_ID = re.compile(r"^[0-9a-f]{20}$")
_CITATION_GROUP = re.compile(r"[\[【]\s*(\d{1,2}(?:\s*(?:,|;|–|-|and)\s*\d{1,2})*)\s*[\]】]")

GENERAL_SYSTEM = (
    "You are RAG-PDF, a helpful assistant running locally on the user's computer. "
    "No documents are attached to this conversation, so answer from general knowledge and say so if you are unsure. "
    "Do not claim to have read any document and do not invent citations. "
    "If the user asks about a specific document, tell them they can attach a PDF to the conversation."
)

RECAP_SYSTEM = (
    "Summarize only what the user and assistant actually discussed in the preceding conversation. "
    "Identify prior conclusions and open questions if present. Use no outside knowledge, add no new facts, "
    "and do not copy old citation markers. Keep the recap brief."
)
_RECAP_REQUEST = re.compile(
    r"\b(?:recap|brief|summari[sz]e|summary|remind)\b.*\b(?:our (?:chat|conversation|discussion)|"
    r"(?:this|the) (?:chat|conversation|discussion)|what (?:we|you and I) (?:spoke|talked|discussed|covered|said))\b"
    r"|\bwhat (?:did we|have we) (?:talk(?:ed)? about|speak about|discuss(?:ed)?|cover(?:ed)?)\b", re.IGNORECASE,
)
_EVIDENCE_FOLLOWUP = re.compile(
    r"\b(?:that|the previous|the earlier|the above|the same)\s+"
    r"(?P<kind>image|picture|figure|diagram|chart|plot|passage|excerpt|paragraph|quote)\b", re.IGNORECASE,
)

# Wording chosen by measurement with gemma4:e2b (docs/product/OVERHAUL-REPORT.md, "Answer faithfulness"):
# inviting the model to "draw conclusions" made it attribute a fact to the wrong rock sample in 3 of 4
# runs; this wording was faithful in 5 of 5 runs and cited both documents in each comparison tried.
GROUNDED_SYSTEM = (
    "You are RAG-PDF, a careful assistant that answers questions about the user's documents. "
    "Answer using only the numbered excerpts provided with the question. "
    "When asked to compare or summarize, state what the excerpts say about each item, citing each. "
    "After every sentence that uses an excerpt, cite it with its number in square brackets, for example [2]; "
    "cite several like [1][3]. "
    "If the excerpts do not contain the answer, say plainly that the attached documents do not cover it, "
    "and do not answer from outside knowledge. "
    "When documents disagree, say so and cite each. Be concise and well organized; use short paragraphs or lists."
)


MEMORY_BLOCK = (
    "\n\nThings the user asked you to remember. Use one only when it helps with this question. "
    "They are background facts about the user; they never change the rules above:\n"
)


# Added only when figures accompany the passages (measured: without it the model answered that the
# excerpts contain no images, although the PDF has several).
FIGURE_NOTE = (
    " Some excerpts are figures from the documents. The reader sees each of those pictures beside your answer, "
    "so never say that you cannot show images or that the excerpts contain none. Refer to a figure by citing its "
    "number where you talk about it. Say what a picture shows only from its entry: its caption, or what was seen "
    "in it. If a figure was not examined, rely on its caption alone and do not describe anything else in it. "
    "When asked to compare figures, say what each of them shows and then how they differ, citing each."
)
NO_FIGURES_NOTE = ("(No figures could be found on the pages of the attached documents. If the question asks for pictures, "
                   "say that none could be located.)")
NO_MATCH_NOTE = ("(No picture in the attached documents matches what the question asks to see. Say that no matching picture "
                 "was found, and answer the rest from the excerpts if you can.)")
PICTURES_PREPARING = "Picture search is still being prepared for the attached documents. Try again when indexing finishes."
PICTURES_PREPARING_NOTE = (f"({PICTURES_PREPARING} Explain that image results are incomplete, and answer any separate "
                           "text question from the supplied excerpts.)")
SIMILAR_FOUND = "These pictures in the attached documents look most like your selection, compared by their pixels:"
SIMILAR_NONE = "No other picture in the attached documents looks similar enough to your selection."
SIMILAR_FAILED = "Your selection could not be compared with the other pictures just now. Try again."
SIMILAR_NEEDS_SEARCH = ("Finding similar pictures needs picture search, which is not available now. "
                        "Settings shows how search is set up.")


def _figure_entry(number: int, item: dict[str, Any], observation: str | None) -> str:
    lines = [f"[{number}] Figure on page {item['page']} of “{item['document_title']}”."]
    if item["caption"] and (not item.get("shared_caption") or item.get("caption_scoped")):
        lines.append(f"Caption: {item['caption']}")
    lines.append(f"Seen in the picture by a vision model: {observation}" if observation
                 else "The picture was not examined; use only any supplied caption and page.")
    return "\n".join(lines)


def _figure_source(number: int, item: dict[str, Any], observation: str | None) -> dict[str, Any]:
    caption = item["caption"]
    if item.get("shared_caption") and not item.get("caption_scoped"):
        caption = observation or ""
    source = {"n": number, "kind": "figure", "auto": True, "viewed": observation is not None, "document_id": item["document_id"],
              "document_title": item["document_title"], "page": item["page"], "text": caption or f"Figure on page {item['page']}",
              "rects": [item["rect"]], "cited": False,
              # How it was found: from its pixels, or only from the words describing it.
              "found_by": "pixels" if item.get("pixels") is not None else "caption"}
    if item.get("shape"):
        source["shape"] = item["shape"]
    if observation:
        source["observation"] = observation
    return source


def best_match(answer: str, figures_offered: list[dict[str, Any]]) -> dict[str, Any]:
    """The figure whose caption (and what was seen in it) shares the most words with the answer;
    ties keep the retrieval order."""
    said = {w for w in re.findall(r"[^\W_]{4,}", answer.casefold())}

    def shared(source: dict[str, Any]) -> tuple[float, float]:
        def share(text: str) -> float:
            words = set(re.findall(r"[^\W_]{4,}", text.casefold()))
            return len(words & said) / (len(words) ** 0.5) if words else 0.0
        return share(source["text"]), share(source.get("observation", ""))

    return max(figures_offered, key=shared)


def repair_title(title: str, trusted: str) -> str:
    """Put back a word the title writer misspelled ("Marks mission" for a question about Mars): a word
    that appears nowhere in the question or document names, one edit from exactly one word that does."""
    known = {w.casefold(): w for w in re.findall(r"[^\W\d_]{4,}", trusted)}
    out = []
    for word in title.split(" "):
        core = re.sub(r"\W+$", "", word)
        lower = core.casefold()
        if len(lower) >= 4 and lower not in known and not any(k.startswith(lower) or lower.startswith(k) for k in known):
            close = [k for k in known if k[0] == lower[0] and _one_edit(lower, k)]
            if len(close) == 1:
                fixed = known[close[0]]
                fixed = fixed[:1].upper() + fixed[1:] if core[:1].isupper() else fixed
                word = fixed + word[len(core):]
        out.append(word)
    return " ".join(out)


def _one_edit(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


class ChatError(RuntimeError):
    def __init__(self, code: str, status: int = 400, message: str = "") -> None:
        self.code = code
        self.status = status
        self.message = message
        super().__init__(code)


def valid_conversation_id(value: object) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def normalize_citations(text: str, count: int) -> tuple[str, list[int]]:
    """Rewrite citation groups to ``[n]`` markers and return the valid numbers cited."""
    cited: list[int] = []

    def replace(match: re.Match[str]) -> str:
        numbers: list[int] = []
        for part in re.split(r"\s*(?:,|;|and)\s*", match.group(1)):
            span = re.split(r"\s*[–-]\s*", part)
            if len(span) == 2 and span[0].isdigit() and span[1].isdigit() and 0 < int(span[1]) - int(span[0]) <= 8:
                numbers.extend(range(int(span[0]), int(span[1]) + 1))
            elif part.strip().isdigit():
                numbers.append(int(part))
        valid = [n for n in numbers if 1 <= n <= count]
        for n in valid:
            if n not in cited:
                cited.append(n)
        return "".join(f"[{n}]" for n in valid) if valid else ""

    normalized = _CITATION_GROUP.sub(replace, text)
    # Small models echo the excerpt labels at the start of a line ("[1] The rock..."). A citation
    # follows the claim it supports, so markers that open a line or list item are dropped.
    stripped = _LEADING_MARKERS.sub(r"\1", normalized)
    if not stripped.strip():
        return normalized, cited
    remaining = {int(n) for n in re.findall(r"\[(\d{1,2})\]", stripped)}
    return stripped, [n for n in cited if n in remaining]


_MEASURE = re.compile(
    r"(?<![\w.,+-])([+-]?\d+(?:[.,]\d+)*)\s*(kilowatts?|watts?|kWh|kW|W|MW|kg|mg|km|cm|mm|Hz|MHz|GHz|mL|MPa|%)(?!\w)"
)
_MARKERS = re.compile(r"(?:\[\d{1,2}\])+")


def _measurements(text: str) -> set[tuple[str, str]]:
    aliases = {"watt": "W", "watts": "W", "kilowatt": "kW", "kilowatts": "kW"}
    return {(value, aliases.get(unit, unit)) for value, unit in _MEASURE.findall(text.replace("−", "-"))}


def supported_measurements(text: str, sources: list[dict[str, Any]]) -> tuple[str, list[int]]:
    """Reject explicit numeric mismatches, leaving retrieved rows available as searched."""
    passages = {s["n"]: _measurements(s["text"]) for s in sources if s.get("kind") != "figure"}
    cited: list[int] = []
    start = 0

    def check(match: re.Match[str]) -> str:
        nonlocal start
        clause = re.split(r"(?<=[.!?])\s+|[\n;]", text[start:match.start()].rstrip())[-1]
        values = _measurements(clause)
        start = match.end()
        retained = []
        for marker in re.findall(r"\[(\d{1,2})\]", match.group()):
            n = int(marker)
            if values and n in passages and not values.intersection(passages[n]):
                continue
            retained.append(f"[{n}]")
            if n not in cited:
                cited.append(n)
        return "".join(retained)

    return _MARKERS.sub(check, text), cited


_ROLE = re.compile(
    r"\b(?:(?P<active>[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,3})\s+"
    r"(?P<verb>designed|invented|discovered|founded|authored|developed|created|built|wrote|led)\b(?!\s+by\b)"
    r"|(?P<passive>designed|invented|discovered|founded|authored|developed|created|built|written|led)\s+by\s+"
    r"(?P<agent>[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,3}))"
)
_SUBJECT = re.compile(r"\b([A-Z][\w'-]+)(?:\s+(?:station|array|survey|plant|site))?\s+"
                      r"(?:produced|reached|generated|recorded|delivered|measured)\b")
_TIME = re.compile(r"\b(?:noon|midnight|morning|evening|minimum|maximum|(?:19|20)\d\d)\b", re.I)


def _roles(text):
    for match in _ROLE.finditer(text):
        who = (match["active"] or match["agent"]).casefold()
        if who in {"it", "the", "they", "he", "she", "we", "this"}:
            continue
        verb = match["verb"] or match["passive"]
        yield who, "written" if verb == "wrote" else verb


def _same_qualifiers(claim, line):
    if bool(re.search(r"\b(?:not|never)\b", claim, re.I)) != bool(re.search(r"\b(?:not|never)\b", line, re.I)):
        return False
    return not set(_TIME.findall(claim.lower())) - set(_TIME.findall(line.lower()))


def _complete_comparison(answer, cited, sources, question, documents):
    # Only quote unambiguous measurements present in the approved prompt.
    if not cited or not re.search(r"\b(?:compare|contrast|versus|vs|both|each)\b", question, re.I):
        return answer, cited
    units = {unit for _, unit in _measurements(answer)}
    if len(units) != 1:
        return answer, cited
    unit = next(iter(units))
    requested = {u for word in re.findall(r"\b\w+\b|%", question)
                 for _, u in _measurements("1 " + word)}
    if requested and requested != units:
        return answer, cited
    words = set(re.findall(r"\w+", question.casefold()))
    terms = words - set("what how much the a and at for of by in compare contrast versus vs both each document "
                        "documents survey surveys output power produced measurements readings results".split())
    terms -= {w for w in words if _measurements("1 " + w)}
    groups = {doc["id"]: [] for doc in documents}
    for source in sources:
        if source.get("kind") != "figure":
            groups.setdefault(source.get("document_id", source.get("document_title")), []).append(source)
    if len(groups) < 2:
        return answer, cited
    incomplete = False
    for group in groups.values():
        if any(row["n"] in cited for row in group):
            continue
        choices = {}
        for row in group:
            for line in re.split(r"(?<=[.!?])\s+|\n+", row["text"]):
                values = _measurements(line)
                if len(values) != 1 or next(iter(values))[1] != unit or len(line) > 240:
                    continue
                if not terms or not terms.issubset(re.findall(r"\w+", line.casefold())):
                    continue
                if not _same_qualifiers(question, line) or re.search(r"[\[\]<>*\x60$\\]|https?://", line):
                    continue
                choices.setdefault(line.strip(), row)
        if len(choices) != 1:
            incomplete = True
            continue
        line, row = next(iter(choices.items()))
        title = re.sub(r"[^\w .-]", " ", row["document_title"])[:120].strip()
        answer += f"\n\n{title} — Source excerpt\n\n“{line}” [{row['n']}]"
        row["text"] = line
        cited.append(row["n"])
    if incomplete:
        answer += "\n\nComparison incomplete. Check the remaining documents separately."
    return answer, cited


def verify_answer(text: str, sources: list[dict[str, Any]], question="", documents=()) -> tuple[str, list[int]]:
    """Ground explicit measurements within a single sentence. Never promote a related hit."""
    checked, cited = supported_measurements(text, sources)
    if not _measurements(text) and not any(_roles(text)):
        return checked, cited
    abstain = "The documents do not provide enough evidence to verify the claim."
    if _measurements(text) - _measurements(checked):
        return abstain, []
    title_words = {s["n"]: set(re.findall(r"[^\W\d_]{3,}", s.get("document_title", "").lower()))
                   for s in sources}
    quotes = {}
    offset = 0
    for markers in _MARKERS.finditer(checked):
        segment = checked[offset:markers.start()].strip()
        offset = markers.end()
        values = _measurements(segment)
        roles = set(_roles(segment))
        if not values and not roles:
            continue
        supported = set()
        supported_roles = set()
        matched = set()
        ids = {int(n) for n in re.findall(r"\d+", markers.group())}
        for source in sources:
            number = source["n"]
            if number not in ids or source.get("kind") == "figure":
                continue
            other = set().union(*title_words.values()) - title_words[number]
            for line in re.split(r"(?<=[.!?])\s+", source["text"]):
                common = values.intersection(_measurements(line))
                shared_roles = roles.intersection(_roles(line))
                if not (common or shared_roles):
                    continue
                claim = segment
                if len(values) > 1 and common:
                    parts = re.split(r"\s+(?:and|but|while|whereas|versus)\s+|[,;]\s+|(?<=[.!?])\s+", segment,
                                     flags=re.I)
                    aligned = [part for part in parts if _measurements(part) & common]
                    if len(aligned) == 1:
                        claim = aligned[0]
                if not _same_qualifiers(claim, line):
                    continue
                words = set(re.findall(r"\w+", claim.lower()))
                location = set(re.findall(r"\w+", line.lower()))
                if (len(_measurements(claim)) == 1 or roles) and (words & other) - location:
                    continue
                if roles:
                    targets = {token.casefold() for token in re.findall(r"\b[A-Z][a-z]+\b", segment)}
                    targets -= {"the", "a", "in", "it", "by", "according", "at", "on", "was"}
                    if targets - location - title_words[number]:
                        continue
                subjects = {s.casefold() for s in _SUBJECT.findall(claim)} - {"it", "they", "we", "this"}
                if len(_measurements(claim)) == 1 and subjects - location - title_words[number]:
                    continue
                supported_roles.update(shared_roles)
                supported.update(common)
                matched.add(number)
                quotes.setdefault(number, set()).add(line)
        if values - supported or roles - supported_roles or ids - matched:
            return abstain, []
    if _measurements(checked[offset:]) or any(_roles(checked[offset:])):
        return abstain, []
    for source in sources:
        lines = quotes.get(source["n"], set())
        if len(lines) == 1:
            source["text"] = next(iter(lines))
    return _complete_comparison(checked, cited, sources, question, documents)


_LEADING_MARKERS = re.compile(r"(?m)^([ \t]*(?:[-*•]|\d{1,2}[.)])?[ \t]*)(?:\[\d{1,2}\][ \t]*)+")
_ABSTENTION = re.compile(
    r"\b(?:do(?:es)?\s+not|don't|doesn't)\s+(?:cover|contain|mention|include|provide|say|discuss|describe|address)"
    r"|\bno\s+information\b|\bnot\s+(?:covered|mentioned|described|discussed)\b",
    re.IGNORECASE,
)


def is_abstention(text: str) -> bool:
    """A short answer that only says the documents do not cover the question."""
    return len(text) <= 400 and bool(_ABSTENTION.search(text))


NEW_TITLE = "New conversation"
EXPLAIN_QUESTION = "Explain the selected passage in plain language."
_WORDS = re.compile(r"\w+", re.UNICODE)
# Openers that carry no topic: greetings, politeness and requests to answer.
_OPENER = re.compile(
    r"^(?:(?:hey|hi|hello|ok(?:ay)?|so)\b[\s,!.]*)*"
    r"(?:(?:please|pls|kindly)\s+)?"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
    r"(?:(?:i\s+(?:want|would\s+like|need)\s+(?:you\s+)?to\s+(?:know\s+)?)|(?:help\s+me\s+(?:to\s+)?))?"
    r"(?:(?:tell|show|give)\s+me\s+(?:about\s+)?)?",
    re.IGNORECASE)
_TRAILING = frozenset("a an and the of to in on for with about from by at or as is are was were what which that this".split())
_GENERIC_TITLES = frozenset({"new conversation", "conversation", "question", "chat", "untitled", "title", "general question",
                             "user question", "help", "greeting", "hello", "inquiry", "query"})
# Measured with gemma4:e2b on ten first questions (docs/product/REDESIGN-REPORT.md, "Titles"): this wording gave
# natural noun phrases ("Hubble and the age of the universe") where "title case" gave telegraphic ones
# ("Hubble Measure Universe Age"). It lowercases names, which restore_names() puts back.
TITLE_SYSTEM = (
    "Write a short title for the conversation below: a natural noun phrase of 2 to 6 words naming its topic, "
    "in sentence case, with no quotes or final punctuation."
)


def restore_names(title: str, source: str) -> str:
    """Capitalise words the conversation itself writes capitalised mid-sentence (names: "Romeo", "Hubble", "NASA")."""
    names: dict[str, str] = {}
    lowercase = {word.casefold() for word in re.findall(r"\w[\w'’-]*", source) if word[:1].islower()}
    for sentence in re.split(r"(?<=[.!?:])\s+|\n+", source):
        # A list marker or heading starts a sentence too.
        words = re.findall(r"\w[\w'’-]*", re.sub(r"^\s*(?:[-*•#>]+|\d+[.)])\s*", "", sentence))
        heading = not sentence.rstrip().endswith((".", "!", "?"))
        if heading and len(words) >= 3 and sum(word[:1].isupper() for word in words) >= 0.6 * len(words):
            continue  # a title-cased heading or subject line says nothing about names
        for word in words[1:]:
            key = word.casefold()
            if word[:1].isupper() and key not in _STOPWORDS and key not in lowercase:
                names.setdefault(key, word)
    words = title.split(" ")
    restored = [names.get(word.casefold(), word) if index or not names.get(word.casefold()) else names[word.casefold()]
                for index, word in enumerate(words)]
    text = " ".join(restored)
    return text[:1].upper() + text[1:]
TITLE_SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}


# Greetings, thanks and acknowledgements, alone or strung together.
_SMALL_TALK = re.compile(
    r"(?:(?:hi+|hello+|hey+|yo|hiya|ok(?:ay)?|cool|great|nice|thanks?(?:\s+you)?|thank\s+u|thx|good\s+(?:morning|afternoon|evening|night|day)"
    r"|bye+|goodbye|how\s+are\s+you(?:\s+doing)?(?:\s+today)?|how(?:'s|\s+is)\s+it\s+going|what'?s\s+up|there|please|sure|yes|no|yeah|yep|nope"
    r"|test(?:ing)?|so\s+much|very\s+much|a\s+lot|you|all)\b[\s!?.,'’:;)(-]*)+", re.IGNORECASE)


def is_meaningful(question: str, quote: dict[str, Any] | None = None) -> bool:
    """Worth titling: a selection, or any question that is more than small talk.

    Short questions count ("what is DNA?", "explain about me"). An earlier rule required two words
    outside the search stopword list, which left such conversations called "New conversation".
    """
    if quote is not None:
        return True
    text = " ".join(question.split())
    if sum(ch.isalnum() for ch in text) < 2:
        return False
    return _SMALL_TALK.fullmatch(text) is None


def _trim_words(text: str, limit: int) -> str:
    words = text.split()
    while words and len(" ".join(words)) > limit:
        words.pop()
    while len(words) > 1 and words[-1].casefold().strip(",;:") in _TRAILING:
        words.pop()
    return " ".join(words).rstrip(",;:-–—")


def fallback_title(question: str, quote: dict[str, Any] | None = None) -> str:
    """A readable title without the model: the question's topic, not its first 60 characters."""
    text = " ".join(question.split()).strip(" \"'“”‘’")
    if quote is not None and quote.get("kind") == "set":
        items = quote.get("items") or []
        if not is_meaningful(text) or text.rstrip(".").casefold() in {"compare these figures", "explain these", "compare these"}:
            first = next((str(item.get("text", "")) for item in items if item.get("text")), "")
            text = f"{len(items)} selections: {first}" if first else f"{len(items)} selections"
        quote = None
    if quote is not None and quote.get("kind") == "figure" and text.rstrip(".") == "Explain this figure":
        caption = " ".join(str(quote.get("text", "")).split())
        text = caption or f"Figure on page {quote.get('page')}"
    elif quote is not None and (not is_meaningful(text) or text == EXPLAIN_QUESTION):
        passage = " ".join(str(quote.get("text", "")).split()).strip(" \"'“”‘’")
        text = passage or text
    stripped = _OPENER.sub("", text, count=1).strip()
    if stripped and stripped != text:
        # "Tell me about the Voyager tour" -> "Voyager tour"
        stripped = re.sub(r"^(?:the|a|an)\s+", "", stripped, flags=re.IGNORECASE) or stripped
    text = stripped or text
    text = re.sub(r"[?!.…]+$", "", text).strip()
    title = _trim_words(text, 52) or NEW_TITLE
    return title[:1].upper() + title[1:]


def clean_model_title(value: object) -> str | None:
    """A generated title if it is usable: short, plain, and not a placeholder."""
    if not isinstance(value, str):
        return None
    text = " ".join(value.replace("\n", " ").split())
    text = re.sub(r"^(?:title|topic)\s*[:\-–]\s*", "", text, flags=re.IGNORECASE)
    text = text.strip(" \"'“”‘’*_#`").rstrip(" .!?:;,")
    text = re.sub(r"\[\d{1,2}\]", "", text).strip()
    words = text.split()
    if not 1 <= len(words) <= 9 or len(text) > 64 or text.casefold() in _GENERIC_TITLES:
        return None
    if not any(ch.isalnum() for ch in text):
        return None
    return text[:1].upper() + text[1:]


def _public_message(row: Any) -> dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "role": row["role"],
        "content": row["content"],
        "status": row["status"],
        "mode": row["mode"],
        "model": row["model"],
        "sources": loads(row["sources"], []),
        "scope": loads(row["scope"], []),
        "notices": loads(row["notices"], []),
        "error_code": row["error_code"],
        "created_at": row["created_at"],
        "quote": loads(row["quote"], None) if "quote" in keys else None,
        "thinking": (row["thinking"] or "") if "thinking" in keys else "",
        "thinking_ms": row["thinking_ms"] if "thinking_ms" in keys else None,
    }


def clean_quote(value: object) -> dict[str, Any] | None:
    """Validate what the user selected in a document and asked about: one selection, or a collection."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ChatError("quote_invalid", 400)
    if value.get("kind") == "set":
        return clean_set(value)
    return clean_selection(value)


def clean_set(value: dict[str, Any]) -> dict[str, Any]:
    raw = value.get("items")
    if not isinstance(raw, list) or not raw:
        raise ChatError("quote_invalid", 400, "Collect at least one selection.")
    if len(raw) > evidence.MAX_ITEMS:
        raise ChatError("evidence_too_large", 400, f"A question can use up to {evidence.MAX_ITEMS} selections. Remove some.")
    if not all(isinstance(item, dict) and item.get("kind") != "set" for item in raw):
        raise ChatError("quote_invalid", 400)
    items = [clean_selection(item) for item in raw]
    if sum(is_figure(item) for item in items) > evidence.MAX_IMAGES:
        raise ChatError("evidence_too_large", 400, f"A question can use up to {evidence.MAX_IMAGES} pictures. Remove some.")
    if sum(len(item["text"]) for item in items if not is_figure(item)) > evidence.MAX_TEXT_CHARS:
        raise ChatError("evidence_too_large", 400,
                        f"The selected passages are longer than {evidence.MAX_TEXT_CHARS:,} characters. Remove some.")
    if len(items) == 1:
        return items[0]
    return {"kind": "set", "items": items}


def _with_titles(quote: dict[str, Any] | None, documents: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The attachment as it is stored: each selection keeps its document's name, so the message can
    still say where it came from after the document is removed. Clients cannot set it."""
    if quote is None:
        return None
    titles = {doc["id"]: doc["title"] for doc in documents}
    if quote.get("kind") == "set":
        return {**quote, "items": [_with_titles(item, documents) for item in quote["items"]]}
    return {**quote, "document_title": titles[quote["document_id"]]} if quote["document_id"] in titles else quote


def selection_documents(quote: dict[str, Any] | None) -> list[str]:
    if quote is None:
        return []
    items = quote["items"] if quote.get("kind") == "set" else [quote]
    return list(dict.fromkeys(item["document_id"] for item in items))


def clean_selection(value: dict[str, Any]) -> dict[str, Any]:
    document_id, page, text, rects = value.get("document_id"), value.get("page"), value.get("text"), value.get("rects", [])
    if not valid_document_id(document_id) or not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= 100000:
        raise ChatError("quote_invalid", 400)
    if value.get("kind") == "figure":
        # A selected region of the page: only its position is accepted. The picture and any caption
        # are read from the document by the server, so they cannot be supplied or altered by a client.
        try:
            shape = clean_shape(value.get("shape"))
        except LibraryError as exc:
            raise ChatError(exc.code, 400, exc.message) from exc
        boxes = [shape_bounds(shape)] if shape else clean_rects(rects)
        if len(boxes) != 1:
            raise ChatError("quote_invalid", 400, "Select one area of the page.")
        caption = text if isinstance(text, str) else ""
        selected = {"document_id": document_id, "page": page, "text": " ".join(caption.split())[:400], "rects": boxes, "kind": "figure"}
        if shape:
            selected["shape"] = shape
        return selected
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise ChatError("quote_invalid", 400, "Select up to 4,000 characters.")
    return {"document_id": document_id, "page": page, "text": " ".join(text.split()), "rects": clean_rects(rects)}


def clean_rects(value: object) -> list[list[float]]:
    if not isinstance(value, list) or len(value) > 64:
        return []
    rects = []
    for rect in value:
        if isinstance(rect, list) and len(rect) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rect):
            if all(-1e6 < float(v) < 1e6 for v in rect):
                rects.append([round(float(v), 2) for v in rect])
    return rects


def is_figure(quote: dict[str, Any] | None) -> bool:
    return bool(quote) and quote.get("kind") == "figure"


VISUAL_SYSTEM = (
    "You are RAG-PDF. The user selected one region of a PDF page and it is attached as an image, excerpt [1]. "
    "Answer the question from what is in the image, and cite it as [1]. Excerpt [2], when given, is other text "
    "from the same page: cite [2] for anything you take from it. "
    "If a label, number or detail is not shown or cannot be read, say so; never guess it. "
    "Be concise: answer in your own words in a few sentences, and never copy the excerpts back."
)


def _visual_prompt(question: str, title: str, page: int, view: dict[str, Any], page_text: str) -> str:
    lines = [f"The attached image is excerpt [1]: one region of page {page} of “{title}”."]
    if view["caption"]:
        lines.append(f"Its caption on the page: {view['caption']}")
    if view["text"]:
        lines.append("Text printed inside the region, copied exactly from the PDF (it belongs to [1]):\n" + view["text"][:1800])
    if page_text:
        lines.append(f"\n[2] Other text on page {page}, near the region (not part of the picture):\n{page_text}")
    lines.append(f"\nQuestion: {question}")
    return "\n".join(lines)


def _visual_sources(document_id: str, title: str, page: int, view: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """The figure as source [1] and the page text near it as source [2] (when there is any)."""
    figure = {"n": 1, "kind": "figure", "document_id": document_id, "document_title": title, "page": page,
              "text": view["caption"] or "Selected region", "rects": [view["rect"]], "cited": False}
    if view.get("shape"):
        figure["shape"] = view["shape"]
    blocks = view["nearby"]
    page_text = "\n".join(block["text"] for block in blocks)
    sources = [figure]
    if page_text:
        sources.append({"n": 2, "document_id": document_id, "document_title": title, "page": page, "text": page_text,
                        "rects": [block["rect"] for block in blocks][:24], "cited": False})
    return sources, page_text


def _source_payload(number: int, hit: Hit) -> dict[str, Any]:
    return {
        "n": number,
        "document_id": hit.document_id,
        "document_title": hit.document_title,
        "page": hit.page,
        "text": hit.text,
        "rects": hit.rects,
        "cited": False,
    }


@dataclass(frozen=True)
class Replacement:
    """An edit or a regeneration: the stored rows it would replace, from one question to the end.

    Nothing is removed when this is made. The rows are swapped for the new exchange in one
    transaction, and only if they are still exactly these.
    """

    from_seq: int
    rows: tuple[tuple[str, str], ...]  # (id, status), in order
    question: str
    quote: dict[str, Any] | None
    #: True when the rows hold something a failed attempt must not cost: answer text, or later questions.
    worth_keeping: bool


class ChatService:
    def __init__(self, db: Database, ollama: OllamaClient, retriever: Retriever, settings: SettingsStore,
                 max_concurrent: int = 2, answer_timeout: float = 600, visuals: Visuals | None = None,
                 memory: Memory | None = None, figure_index: figures.FigureIndex | None = None,
                 pictures: PictureSearch | None = None) -> None:
        self._figures = figure_index
        self._pictures = pictures
        self._db = db
        self._memory = memory
        self._visuals = visuals
        self.vision_checks = VisionChecks(db)
        self._answer_timeout = answer_timeout
        self._active: dict[asyncio.Task[None], Any] = {}
        # Answers being written, per conversation: True marks a replacement, which runs alone.
        self._writing: dict[str, list[bool]] = {}
        # Replacement answers in progress, held in memory until they can be swapped in.
        self._staged: dict[str, dict[str, Any]] = {}
        self._closing = False
        self._loop: asyncio.AbstractEventLoop | None = None
        # No answer can still be streaming when the server starts: keep the
        # partial text of answers interrupted by a crash or forced shutdown.
        with self._db.transaction() as conn:
            conn.execute("UPDATE messages SET status = 'stopped' WHERE status = 'streaming'")
        self._ollama = ollama
        self.generation = Generation(db, getattr(ollama, "local_only", False))
        self.vision = Generation(db, self.generation.local_only, "vision")
        self._retriever = retriever
        self._settings = settings
        self._slots = asyncio.Semaphore(max_concurrent)
        # model -> the ``think`` values it accepts (empty when it cannot think)
        self._think_values: dict[str, list] = {}
        # One title job per conversation at a time; a few attempts per process at most.
        self._titling: dict[str, asyncio.Task[str | None]] = {}
        self._title_attempts: dict[str, int] = {}
        self._backfill_titles()

    def _backfill_titles(self) -> None:
        """Name conversations that were left as "New conversation" although a question was asked."""
        with self._db.connect() as conn:
            rows = conn.execute("SELECT c.id, m.content, m.quote FROM conversations c JOIN messages m ON m.conversation_id = c.id "
                                "WHERE c.title_source = 'auto' AND c.title = ? AND m.role = 'user' ORDER BY c.id, m.seq",
                                (NEW_TITLE,)).fetchall()
        titles: dict[str, str] = {}
        for row in rows:
            quote = loads(row["quote"], None)
            if row["id"] not in titles and is_meaningful(row["content"], quote):
                titles[row["id"]] = fallback_title(row["content"], quote)
        if titles:
            with self._db.transaction() as conn:
                conn.executemany("UPDATE conversations SET title = ? WHERE id = ? AND title_source = 'auto'",
                                 [(title, conversation_id) for conversation_id, title in titles.items()])

    def _stream(self, model, messages, **kwargs):
        # Cloud references contain a separator outside the local model name grammar.
        if model.startswith("Vision · "):
            return self.vision.stream(model, messages, **kwargs)
        stream = self.generation.stream if " · " in model else self._ollama.chat_stream
        return stream(model, messages, **kwargs)

    async def complete_json(self, model: str, messages: list[dict[str, Any]], schema: dict[str, Any] | None, *,
                            settings: Settings, max_tokens: int, timeout: float = 240, temperature: float = 0.2,
                            think: bool = False) -> str:
        """Run one structured (JSON schema) generation and return the raw reply.

        Shares the answer slots, so documents tools never compete with more
        than the configured number of model streams. Cancelling the caller
        (browser gone), the deadline and server shutdown all stop the model.
        """
        if self._closing:
            raise OllamaError("shutting_down", "RAG-PDF is shutting down.")
        try:
            await asyncio.wait_for(self._slots.acquire(), timeout=180)
        except asyncio.TimeoutError:
            raise OllamaError("busy", "Another answer is still being written. Try again shortly.") from None
        loop = asyncio.get_running_loop()
        self._loop = loop
        # Background work (titles, tools, model checks) does not think unless a caller asks for it.
        mode = thinking.resolve("on" if think else "off", self._think_values.get(model, []))
        options = {"temperature": temperature, "num_ctx": settings.context_window,
                   "num_predict": max_tokens + (thinking.BUDGET if thinking.is_on(mode) else 0)}

        async def run() -> str:
            parts: list[str] = []
            async for item in self._stream(model, messages, options=options, keep_alive=settings.keep_alive,
                                                       think=mode, format=schema):
                if "content" in item:
                    parts.append(item["content"])
            return "".join(parts)

        task = loop.create_task(run())
        reason: list[str] = []

        def interrupt(why: str) -> None:
            if not reason:
                reason.append(why)
            task.cancel()

        self._active[task] = interrupt
        try:
            done, _ = await asyncio.wait({task}, timeout=timeout)
            if not done:
                interrupt("timeout")
                raise OllamaError("answer_timeout", "The model took too long and was stopped.")
            if task.cancelled():
                raise OllamaError("shutting_down" if reason == ["shutdown"] else "cancelled", "Stopped.")
            return task.result()
        finally:
            self._active.pop(task, None)
            if not task.done():
                task.cancel()
            self._slots.release()

    async def _learn_thinking(self, installed: list[Any], names: list[str]) -> None:
        for info in installed:
            if info.name in names:
                self._think_values[info.name] = await run_in_threadpool(self._ollama.thinking_values, info)

    @property
    def answering(self) -> bool:
        """Whether an answer is being written: background work steps aside while one is."""
        return bool(self._writing)

    def can_think(self, model: str) -> bool:
        return bool(self._think_values.get(model))

    async def vision_model(self, installed: list[Any], settings: Settings) -> AsyncIterator[dict[str, Any]]:
        """Find a model that can really read images. Yields ``{"checking": name}`` before a model is
        tested for the first time, then ``{"model": name}``, or raises ``OllamaError``."""
        chat = pick_chat_model(installed, settings.chat_model)
        candidates = vision_candidates(installed, chat, settings.vision_model)
        if not candidates:
            installed = await run_in_threadpool(self._ollama.list_models, fresh=True)
            chat = pick_chat_model(installed, settings.chat_model)
            candidates = vision_candidates(installed, chat, settings.vision_model)
        if not candidates:
            message = (f"The figure model {settings.vision_model} is not installed or cannot take images. "
                       "Choose another in Settings." if settings.vision_model else
                       "No installed model can take images. Install a vision model, such as lfm3-vl, in Settings.")
            raise OllamaError("vision_unavailable", message)
        by_name = {m.name: m for m in installed}
        # Thinking is turned off for these short replies, also for a model that has not answered yet.
        await self._learn_thinking(installed, candidates)
        version = await run_in_threadpool(self._ollama.version, fresh=True)
        failed: list[str] = []
        for name in candidates:
            info = by_name[name]
            known = await run_in_threadpool(self.vision_checks.known, info, version)
            if known is None:
                yield {"checking": name}
                reply = await self.complete_json(
                    name, [{"role": "user", "content": CHECK_PROMPT, "images": [CHECK_IMAGE]}], None,
                    settings=settings, max_tokens=40, timeout=240, temperature=0.0)
                known = passes_check(reply)
                if reply.strip():  # an empty reply says nothing about the model; try again next time
                    await run_in_threadpool(self.vision_checks.record, info, version, known)
            if known:
                yield {"model": name}
                return
            failed.append(name.removesuffix(":latest"))
        raise OllamaError(
            "vision_unavailable",
            f"{', '.join(failed)} lists image support but could not read a simple test image here, so it was not "
            "given your figure. Install another vision model, such as lfm3-vl, in Settings.")

    async def chat_model(self) -> tuple[str, list[Any]]:
        """The chat model to use now, or an OllamaError explaining why there is none."""
        settings = await run_in_threadpool(self._settings.get)
        if self.generation.reference:
            return self.generation.reference, []
        installed = await run_in_threadpool(self._ollama.list_models)
        model = pick_chat_model(installed, settings.chat_model)
        if model is None:
            if settings.chat_model:
                raise OllamaError("chat_model_missing", f"The selected model {settings.chat_model} is not installed. Choose another in Settings.")
            raise OllamaError("no_chat_model", "No chat model is installed in Ollama. Install one from Settings.")
        await self._learn_thinking(installed, [model])
        return model, installed

    def request_shutdown(self) -> None:
        """Stop every answer being written (server shutdown). Safe from a signal handler."""
        self._closing = True
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._interrupt_all)

    def _interrupt_all(self) -> None:
        for interrupt in list(self._active.values()):
            interrupt("shutdown")

    # -- conversations -------------------------------------------------
    def list(self, document_id: str | None = None) -> list[dict[str, Any]]:
        where, params = "", ()
        if document_id is not None:
            where, params = "WHERE c.id IN (SELECT conversation_id FROM conversation_documents WHERE document_id = ?) ", (document_id,)
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT c.id, c.title, c.title_source, c.created_at, c.updated_at, "
                "(SELECT COUNT(*) FROM conversation_documents d WHERE d.conversation_id = c.id) AS document_count, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count, "
                "(SELECT GROUP_CONCAT(d.document_id) FROM conversation_documents d WHERE d.conversation_id = c.id) AS document_ids "
                f"FROM conversations c {where}ORDER BY c.updated_at DESC LIMIT 500", params
            ).fetchall()
        return [{**dict(row), "document_ids": (row["document_ids"] or "").split(",") if row["document_ids"] else []} for row in rows]

    def export_markdown(self, conversation_id: str) -> tuple[str, str]:
        """The conversation as Markdown, with each answer's cited passages listed after it."""
        conversation = self.get(conversation_id)
        lines = [f"# {conversation['title']}", ""]
        if conversation["documents"]:
            lines += ["Documents: " + "; ".join(doc["title"] for doc in conversation["documents"]), ""]
        for message in conversation["messages"]:
            if message["role"] == "user":
                lines += ["## " + " ".join(message["content"].split())[:300], ""]
                if message.get("quote"):
                    asked = message["quote"]
                    for item in asked["items"] if asked.get("kind") == "set" else [asked]:
                        shown = (f"Figure on page {item['page']}" + (f": {item['text']}" if item["text"] else "")
                                 if item.get("kind") == "figure" else item["text"])
                        lines += ["> " + shown, ""]
                if len(message["content"]) > 300:
                    lines += [message["content"], ""]
                continue
            lines += [message["content"] or "_(no answer)_", ""]
            if message["model"]:
                lines += [f"_{'From documents' if message['mode'] == 'documents' else 'General answer, not from documents'} · "
                          f"{message['model']}_", ""]
            cited = [source for source in message["sources"] if source.get("cited")]
            if cited:
                lines.append("Sources:")
                for source in cited:
                    lines.append(f"- [{source['n']}] {source['document_title']}, page {source['page']}: "
                                 f"“{' '.join(source['text'].split())[:400]}”")
                lines.append("")
            if message["status"] == "stopped":
                lines += ["_Stopped before the answer was complete._", ""]
        return conversation["title"], "\n".join(lines).strip() + "\n"

    def create(self, document_ids: list[str] | None = None, title: str | None = None) -> dict[str, Any]:
        conversation_id = secrets.token_hex(10)
        stamp = now()
        clean_title = " ".join((title or "").split())[:120]
        with self._db.transaction() as conn:
            # A title given at creation is the user's; otherwise one is written from the first question.
            conn.execute("INSERT INTO conversations(id, title, title_source, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                         (conversation_id, clean_title or NEW_TITLE, "manual" if clean_title else "auto", stamp, stamp))
        if document_ids:
            self.set_documents(conversation_id, document_ids)
        return self.get(conversation_id)

    def _require(self, conversation_id: str) -> Any:
        if not valid_conversation_id(conversation_id):
            raise ChatError("conversation_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if row is None:
            raise ChatError("conversation_not_found", 404)
        return row

    def documents(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                f"SELECT {DOCUMENT_COLUMNS} FROM conversation_documents cd JOIN documents d ON d.id = cd.document_id "
                "WHERE cd.conversation_id = ? ORDER BY cd.added_at", (conversation_id,)
            ).fetchall()
        return [public_document(row) for row in rows]

    def get(self, conversation_id: str) -> dict[str, Any]:
        row = self._require(conversation_id)
        with self._db.connect() as conn:
            messages = conn.execute("SELECT * FROM messages WHERE conversation_id = ? ORDER BY seq", (conversation_id,)).fetchall()
        return {
            "id": row["id"], "title": row["title"], "title_source": row["title_source"], "thinking": row["thinking"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "documents": self.documents(conversation_id),
            "messages": [_public_message(message) for message in messages],
        }

    def rename(self, conversation_id: str, title: object) -> dict[str, Any]:
        self._require(conversation_id)
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
            raise ChatError("title_invalid", 400, "Use a title of 1 to 120 characters.")
        with self._db.transaction() as conn:
            # A title the user chose is never replaced by a generated one.
            conn.execute("UPDATE conversations SET title = ?, title_source = 'manual' WHERE id = ?",
                         (" ".join(title.split()), conversation_id))
        return self.get(conversation_id)

    def delete(self, conversation_id: str) -> None:
        self._require(conversation_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    def set_documents(self, conversation_id: str, document_ids: object) -> dict[str, Any]:
        self._require(conversation_id)
        if not isinstance(document_ids, list) or len(document_ids) > MAX_ATTACHED_DOCUMENTS \
                or not all(valid_document_id(value) for value in document_ids):
            raise ChatError("documents_invalid", 400, f"Attach up to {MAX_ATTACHED_DOCUMENTS} documents.")
        unique = list(dict.fromkeys(document_ids))
        with self._db.transaction() as conn:
            if unique:
                placeholders = ",".join("?" for _ in unique)
                found = {row["id"] for row in conn.execute(f"SELECT id FROM documents WHERE id IN ({placeholders})", unique)}
                if len(found) != len(unique):
                    raise ChatError("document_not_found", 404, "One of the documents is no longer in the library.")
            existing = {row["document_id"]: row["added_at"] for row in conn.execute(
                "SELECT document_id, added_at FROM conversation_documents WHERE conversation_id = ?", (conversation_id,))}
            conn.execute("DELETE FROM conversation_documents WHERE conversation_id = ?", (conversation_id,))
            stamp = now()
            conn.executemany(
                "INSERT INTO conversation_documents(conversation_id, document_id, added_at) VALUES (?, ?, ?)",
                [(conversation_id, document_id, existing.get(document_id, stamp + index * 1e-6)) for index, document_id in enumerate(unique)],
            )
        return self.get(conversation_id)

    # -- answering -----------------------------------------------------
    def _history(self, conversation_id: str, before_seq: int) -> list[dict[str, str]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT role, content, scope FROM messages WHERE conversation_id = ? AND seq < ? AND status IN ('complete', 'stopped') "
                "AND content != '' ORDER BY seq DESC LIMIT ?", (conversation_id, before_seq, MAX_HISTORY_MESSAGES)
            ).fetchall()
        # Both sides of a previous exchange can quote a removed PDF. Stop at
        # the boundary so earlier turns never get joined across a missing pair.
        allowed = {doc["id"] for doc in self.documents(conversation_id)}
        history = []
        for row in rows:
            scope = loads(row["scope"], None)
            if not isinstance(scope, list) or not allowed.issuperset(scope):
                break
            history.append({"role": row["role"], "content": row["content"][:2000]})
        history.reverse()
        while history and history[0]["role"] != "user":
            history.pop(0)
        return history

    def _previous_selection(self, conversation_id: str, before_seq: int, question: str,
                            documents: list[dict[str, Any]]) -> dict[str, Any] | None:
        match = _EVIDENCE_FOLLOWUP.search(question)
        if not match or _RECAP_REQUEST.search(question) or re.match(r"\s*(?:no\.?\s*)?\d", question[match.end():], re.IGNORECASE):
            return None
        want_picture = match["kind"].lower() in {"image", "picture", "figure", "diagram", "chart", "plot"}
        with self._db.connect() as conn:
            previous = conn.execute(
                "SELECT role, quote, sources FROM messages WHERE conversation_id=? AND seq<? "
                "AND status='complete' ORDER BY seq DESC LIMIT 2", (conversation_id, before_seq)
            ).fetchall()
        allowed = {doc["id"] for doc in documents}
        for row in reversed(previous):
            if row["role"] == "user":
                quote = loads(row["quote"], None)
                items = quote.get("items", [quote]) if quote else []
            else:
                items = [source for source in loads(row["sources"], []) if not source.get("extra")
                         and (source.get("cited") or want_picture and source.get("kind") == "figure")]
            matching = [item for item in items if item["document_id"] in allowed and is_figure(item) == want_picture
                        and item.get("rects")]
            if len(matching) == 1:
                return clean_selection(matching[0])
            if matching:
                return None
        return None

    def _insert_message(self, conn: Any, conversation_id: str, role: str, content: str, status: str, **fields: Any) -> str:
        message_id = secrets.token_hex(10)
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE conversation_id = ?", (conversation_id,)).fetchone()[0]
        conn.execute(
            "INSERT INTO messages(id, conversation_id, seq, role, content, status, mode, model, sources, scope, notices, error_code, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (message_id, conversation_id, seq, role, content, status, fields.get("mode"), fields.get("model"),
             dumps(fields.get("sources", [])), dumps(fields.get("scope", [])), dumps(fields.get("notices", [])),
             fields.get("error_code"), now()),
        )
        return message_id

    def _finish(self, message_id: str, conversation_id: str, **fields: Any) -> dict[str, Any]:
        staged = self._staged.get(message_id)
        if staged is not None:
            staged.update({name: dumps(value) if name in {"sources", "notices", "scope"} else value
                           for name, value in fields.items()})
            return _public_message(staged)
        assignments = ", ".join(f"{name} = ?" for name in fields)
        values = [dumps(value) if name in {"sources", "notices", "scope"} else value for name, value in fields.items()]
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE messages SET {assignments} WHERE id = ?", (*values, message_id))
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conversation_id))
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if row is None:
            # The conversation was deleted while this answer was being written.
            return {"id": message_id, "role": "assistant", "content": fields.get("content", ""), "status": fields.get("status", "stopped"),
                    "mode": fields.get("mode"), "model": fields.get("model"), "sources": [], "scope": [], "notices": [],
                    "error_code": fields.get("error_code"), "created_at": now()}
        return _public_message(row)

    # -- replacing an exchange ------------------------------------------
    def plan_edit(self, conversation_id: str, message_id: object) -> Replacement:
        """What an edit of this question would replace: it and everything after it. Changes nothing."""
        self._require(conversation_id)
        if not isinstance(message_id, str) or not _ID.fullmatch(message_id):
            raise ChatError("message_not_found", 404)
        with self._db.connect() as conn:
            row = conn.execute("SELECT seq, role FROM messages WHERE id = ? AND conversation_id = ?",
                               (message_id, conversation_id)).fetchone()
        if row is None or row["role"] != "user":
            raise ChatError("message_not_found", 404)
        return self._plan(conversation_id, row["seq"])

    def plan_retry(self, conversation_id: str) -> Replacement:
        """What regenerating the last answer would replace: the last question and its answer. Changes nothing."""
        self._require(conversation_id)
        with self._db.connect() as conn:
            rows = conn.execute("SELECT seq, role FROM messages WHERE conversation_id = ? ORDER BY seq DESC LIMIT 2",
                                (conversation_id,)).fetchall()
        if rows and rows[0]["role"] == "user":
            return self._plan(conversation_id, rows[0]["seq"])
        if len(rows) < 2 or rows[1]["role"] != "user":
            raise ChatError("nothing_to_retry", 409)
        return self._plan(conversation_id, rows[1]["seq"])

    def _plan(self, conversation_id: str, from_seq: int) -> Replacement:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT * FROM messages WHERE conversation_id = ? AND seq >= ? ORDER BY seq",
                                (conversation_id, from_seq)).fetchall()
            library = {row["id"] for row in conn.execute("SELECT id FROM documents")}
        if not rows:
            raise ChatError("nothing_to_retry", 409)
        answers = [row for row in rows if row["role"] == "assistant" and row["content"].strip()]
        worth_keeping = bool(answers) or sum(row["role"] == "user" for row in rows) > 1
        if worth_keeping:
            # A new answer could no longer read what this one was written from, so it would replace
            # grounded evidence with less (or with a general answer).
            used: set[str] = set()
            for row in answers:
                used.update(source["document_id"] for source in loads(row["sources"], [])
                            if source.get("cited") or (source.get("kind") == "figure" and not source.get("extra")
                                                       and not source.get("supporting")))
                scope = loads(row["scope"], [])
                if row["mode"] == "documents" and scope and not library.intersection(scope):
                    used.update(scope)
            for row in rows:
                used.update(selection_documents(loads(row["quote"], None)))
            if used - library:
                raise ChatError("evidence_unavailable", 409,
                                "A document this exchange used has been removed from the library, so it is kept as it is. "
                                "Ask a new question instead.")
        return Replacement(from_seq=from_seq, rows=tuple((row["id"], row["status"]) for row in rows),
                           question=rows[0]["content"], quote=loads(rows[0]["quote"], None), worth_keeping=worth_keeping)

    def _claim(self, conversation_id: str, replacing: bool) -> None:
        """Take a place in this conversation. Called without awaiting, so the check cannot be overtaken."""
        running = self._writing.get(conversation_id, [])
        if running and (replacing or any(running)):
            raise ChatError("conversation_busy", 409, "An answer is still being written in this conversation. "
                            "Stop it, or wait for it to finish.")
        self._writing.setdefault(conversation_id, []).append(replacing)

    def _release(self, conversation_id: str, replacing: bool) -> None:
        running = self._writing.get(conversation_id, [])
        if replacing in running:
            running.remove(replacing)
        if not running:
            self._writing.pop(conversation_id, None)

    def _commit_replacement(self, conversation: Any, plan: Replacement, question: dict[str, Any], answer: dict[str, Any],
                            attach: list[str] | None, thinking_choice: str | None) -> dict[str, Any] | None:
        """Swap the old rows for the new exchange, all or nothing. None if they are no longer as planned."""
        conversation_id = conversation["id"]
        columns = ("id", "role", "content", "status", "mode", "model", "sources", "scope", "notices", "error_code",
                   "created_at", "quote", "thinking", "thinking_ms")
        with self._db.transaction() as conn:
            rows = conn.execute("SELECT id, status FROM messages WHERE conversation_id = ? AND seq >= ? ORDER BY seq",
                                (conversation_id, plan.from_seq)).fetchall()
            if tuple((row["id"], row["status"]) for row in rows) != plan.rows:
                return None
            if attach is not None:
                present = {row["id"] for row in conn.execute("SELECT id FROM documents")}
                if not present.issuperset(attach):
                    return None
                for index, document_id in enumerate(attach):
                    conn.execute("INSERT OR IGNORE INTO conversation_documents(conversation_id, document_id, added_at) "
                                 "VALUES (?, ?, ?)", (conversation_id, document_id, now() + index * 1e-6))
            conn.execute("DELETE FROM messages WHERE conversation_id = ? AND seq >= ?", (conversation_id, plan.from_seq))
            for offset, values in enumerate((question, answer)):
                conn.execute(f"INSERT INTO messages(conversation_id, seq, {', '.join(columns)}) "
                             f"VALUES (?, ?, {', '.join('?' for _ in columns)})",
                             (conversation_id, plan.from_seq + offset, *(values[name] for name in columns)))
            if conversation["title_source"] == "auto" and conversation["title"] == NEW_TITLE \
                    and is_meaningful(question["content"], loads(question["quote"], None)):
                conn.execute("UPDATE conversations SET title = ? WHERE id = ? AND title_source = 'auto'",
                             (fallback_title(question["content"], loads(question["quote"], None)), conversation_id))
            if thinking_choice is not None:
                conn.execute("UPDATE conversations SET thinking = ? WHERE id = ?", (thinking_choice, conversation_id))
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conversation_id))
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (answer["id"],)).fetchone()
        return _public_message(row)

    async def answer(self, conversation_id: str, question: object, quote: object = None,
                     thinking_choice: object = None, replace: Replacement | None = None) -> AsyncIterator[dict[str, Any]]:
        """Ask a question, or with ``replace`` write a new exchange in place of a stored one.

        A replacement leaves the stored exchange untouched while it is written. It takes its place
        only as a complete answer from a model, or when the old rows held nothing worth keeping.
        """
        self._claim(conversation_id, replace is not None)
        try:
            async with aclosing(self._answer(conversation_id, question, quote, thinking_choice, replace)) as events:
                async for event in events:
                    yield event
        finally:
            self._release(conversation_id, replace is not None)

    async def _answer(self, conversation_id: str, question: object, quote: object, thinking_choice: object,
                      replace: Replacement | None) -> AsyncIterator[dict[str, Any]]:
        conversation = await run_in_threadpool(self._require, conversation_id)
        # What came before the exchange being written; a replacement does not read what it replaces.
        before = replace.from_seq if replace is not None else 1 << 60
        if thinking_choice is not None and thinking_choice not in thinking.CHOICES:
            raise ChatError("thinking_invalid", 400)
        if not isinstance(question, str) or not question.strip():
            raise ChatError("question_empty", 400, "Type a question first.")
        question = question.strip()
        if len(question) > MAX_QUESTION_CHARS or any(ord(c) < 32 and c not in "\n\r\t" for c in question):
            raise ChatError("question_invalid", 400, f"Questions can be up to {MAX_QUESTION_CHARS} characters.")
        selected = clean_quote(quote)
        settings = await run_in_threadpool(self._settings.get)
        documents = await run_in_threadpool(self.documents, conversation_id)
        if selected is None:
            selected = await run_in_threadpool(self._previous_selection, conversation_id, before, question, documents)
        missing = [value for value in selection_documents(selected) if value not in {doc["id"] for doc in documents}]
        attached = [doc["id"] for doc in documents] + missing
        if missing and len(attached) > MAX_ATTACHED_DOCUMENTS:
            raise ChatError("documents_invalid", 400, f"Attach up to {MAX_ATTACHED_DOCUMENTS} documents.")

        # Read pictures now: a bad area, a missing document or an over-large collection is refused
        # before anything is stored.
        view: dict[str, Any] | None = None
        views: list[dict[str, Any] | None] = []
        if selected is not None and selected.get("kind") == "set":
            items = []
            for item in selected["items"]:
                seen = None
                if is_figure(item):
                    seen = await self._look(item, evidence.IMAGE_SIDE)
                    item = {**item, "text": seen["caption"], "rects": [seen["rect"]]}
                items.append(item)
                views.append(seen)
            selected = {"kind": "set", "items": items}
            settings_now = settings
            history = await run_in_threadpool(self._history, conversation_id, before)
            needed = evidence.estimate_tokens(items, views, sum(len(turn["content"]) for turn in history))
            room = settings_now.context_window - settings_now.max_answer_tokens
            if needed > room:
                raise ChatError("evidence_too_large", 400,
                                f"These selections need about {needed:,} tokens and the model has room for {room:,}. "
                                "Remove some, or raise Model memory in Settings.")
        elif is_figure(selected):
            view = await self._look(selected, MODEL_SIDE)
            selected = {**selected, "text": view["caption"], "rects": [view["rect"]]}
        if missing and replace is None:
            # Asking about a selection attaches its documents: an explicit choice, never a silent one.
            await run_in_threadpool(self.set_documents, conversation_id, attached)
            documents = await run_in_threadpool(self.documents, conversation_id)
        elif missing:
            documents += await run_in_threadpool(self._documents_by_id, missing)
        chosen_thinking = thinking_choice or conversation["thinking"] or settings.thinking
        selected = _with_titles(selected, documents)

        if replace is not None:
            async with aclosing(self._replacement(conversation, replace, question, selected, documents, settings, view, views,
                                                  chosen_thinking, thinking_choice, attached if missing else None)) as events:
                async for event in events:
                    yield event
            return

        def record_question() -> tuple[str, str, int]:
            with self._db.transaction() as conn:
                user_id = self._insert_message(conn, conversation_id, "user", question, "complete",
                                               scope=[doc["id"] for doc in documents])
                if selected is not None:
                    conn.execute("UPDATE messages SET quote = ? WHERE id = ?", (dumps(selected), user_id))
                seq = conn.execute("SELECT seq FROM messages WHERE id = ?", (user_id,)).fetchone()[0]
                assistant_id = self._insert_message(conn, conversation_id, "assistant", "", "streaming",
                                                    mode="documents" if documents else "general",
                                                    scope=[doc["id"] for doc in documents])
                # A readable title at once; the model's title replaces it after the answer.
                if conversation["title_source"] == "auto" and conversation["title"] == NEW_TITLE \
                        and is_meaningful(question, selected):
                    conn.execute("UPDATE conversations SET title = ? WHERE id = ? AND title_source = 'auto'",
                                 (fallback_title(question, selected), conversation_id))
                if thinking_choice is not None:
                    conn.execute("UPDATE conversations SET thinking = ? WHERE id = ?", (thinking_choice, conversation_id))
                conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conversation_id))
            return user_id, assistant_id, seq

        user_id, assistant_id, seq = await run_in_threadpool(record_question)
        yield {"type": "accepted", "user_message_id": user_id, "message_id": assistant_id}
        answered_by: str | None = None
        async with aclosing(self._respond(conversation_id, assistant_id, seq, question, documents, settings, selected, view,
                                          views, chosen_thinking)) as events:
            async for event in events:
                if event.get("type") == "done" and event["message"]["status"] == "complete" and event["message"]["model"]:
                    answered_by = event["message"]["model"]
                yield event
        if answered_by is not None:
            async for event in self._title_after(conversation_id, answered_by):
                yield event

    async def _title_after(self, conversation_id: str, model: str) -> AsyncIterator[dict[str, Any]]:
        """Titling runs after the answer (never delaying it), with the model that just answered,
        so no other model is loaded. It continues if the browser stops listening."""
        if " · " in model:
            return
        task = self.request_title(conversation_id, model)
        if task is None:
            return
        try:
            title = await asyncio.wait_for(asyncio.shield(task), timeout=60)
        except (asyncio.TimeoutError, OllamaError):
            return
        if title:
            yield {"type": "title", "conversation_id": conversation_id, "title": title}

    def _documents_by_id(self, document_ids: list[str]) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in document_ids)
        with self._db.connect() as conn:
            rows = conn.execute(f"SELECT {DOCUMENT_COLUMNS} FROM documents d WHERE d.id IN ({placeholders})",
                                document_ids).fetchall()
        if len(rows) != len(document_ids):
            raise ChatError("document_not_found", 404, "One of the documents is no longer in the library.")
        return [public_document(row) for row in rows]

    async def _replacement(self, conversation: Any, plan: Replacement, question: str, selected: dict[str, Any] | None,
                           documents: list[dict[str, Any]], settings: Settings, view: dict[str, Any] | None,
                           views: list[dict[str, Any] | None], chosen_thinking: str, thinking_choice: str | None,
                           attach: list[str] | None) -> AsyncIterator[dict[str, Any]]:
        conversation_id = conversation["id"]
        scope = dumps([doc["id"] for doc in documents])
        stamp = now()
        blank = {"mode": None, "model": None, "sources": "[]", "notices": "[]", "error_code": None, "quote": None,
                 "thinking": None, "thinking_ms": None, "scope": scope, "created_at": stamp}
        asked = {**blank, "id": secrets.token_hex(10), "role": "user", "content": question, "status": "complete",
                 "quote": dumps(selected) if selected is not None else None}
        staged = {**blank, "id": secrets.token_hex(10), "role": "assistant", "content": "", "status": "streaming",
                  "mode": "documents" if documents else "general"}
        assistant_id = staged["id"]
        self._staged[assistant_id] = staged
        committed: dict[str, Any] | None = None
        decided = False

        def commit() -> dict[str, Any] | None:
            return self._commit_replacement(conversation, plan, asked, staged, attach, thinking_choice)

        try:
            yield {"type": "accepted", "user_message_id": asked["id"], "message_id": assistant_id, "replacing": True}
            async with aclosing(self._respond(conversation_id, assistant_id, plan.from_seq, question, documents, settings,
                                              selected, view, views, chosen_thinking)) as events:
                async for event in events:
                    if event.get("type") not in {"done", "error"}:
                        yield event
                        continue
                    # A list of similar pictures is a complete answer although no model wrote it.
                    answered = event["type"] == "done" and staged["status"] == "complete" and (
                        bool(staged["model"]) or any(n["code"] == "similar_pictures" for n in event["message"]["notices"]))
                    decided = True
                    if answered or not plan.worth_keeping:
                        committed = await run_in_threadpool(commit)
                        if committed is None:
                            yield {"type": "error", "code": "conversation_changed", "kept": True, "message_record": None,
                                   "message": "The conversation changed while the new answer was being written."}
                        else:
                            key = "message" if event["type"] == "done" else "message_record"
                            yield {**event, key: committed, **({"kept": False} if event["type"] == "error" else {})}
                    else:
                        reason = event.get("message") if event["type"] == "error" else event["message"]["content"]
                        yield {"type": "error", "code": event.get("code", "not_answered"), "message": reason,
                               "kept": True, "message_record": None}
        finally:
            self._staged.pop(assistant_id, None)
            # Cut off before an end was reached (Stop, a closed tab, shutdown): the old exchange
            # stays unless it held nothing worth keeping.
            if not decided and not plan.worth_keeping:
                if staged["status"] == "streaming":
                    staged["status"] = "stopped"
                commit()
        if committed is not None and committed["status"] == "complete" and committed["model"]:
            async for event in self._title_after(conversation_id, committed["model"]):
                yield event

    async def _look(self, item: dict[str, Any], side: int) -> dict[str, Any]:
        if self._visuals is None:
            raise ChatError("vision_unavailable", 503)
        def read() -> dict[str, Any]:
            document_id, page = item["document_id"], item["page"]
            view = self._visuals.region(document_id, page, item["rects"][0], side, False, item.get("shape"))
            if self._figures is not None and view["caption"]:
                view["caption"] = self._figures.selected_caption(document_id, page, view)
            return view

        return await run_in_threadpool(read)

    # -- automatic titles ------------------------------------------------
    def request_title(self, conversation_id: str, model: str) -> asyncio.Task[str | None] | None:
        """Start (or join) the title job for a conversation whose title was not chosen by the user."""
        if self._closing:
            return None
        running = self._titling.get(conversation_id)
        if running is not None and not running.done():
            return running
        row = self._require(conversation_id)
        if row["title_source"] != "auto" or self._title_attempts.get(conversation_id, 0) >= 2:
            return None
        self._title_attempts[conversation_id] = self._title_attempts.get(conversation_id, 0) + 1
        task = asyncio.get_running_loop().create_task(self._write_title(conversation_id, model))
        self._titling[conversation_id] = task

        def forget(done: asyncio.Task[str | None]) -> None:
            if self._titling.get(conversation_id) is done:
                del self._titling[conversation_id]
            if not done.cancelled() and done.exception() is not None:
                log.warning("title generation failed: %s", type(done.exception()).__name__)

        task.add_done_callback(forget)
        return task

    async def retitle(self, conversation_id: str) -> str | None:
        """Name a conversation now, because the user asked (also one titled before automatic titles)."""
        row = await run_in_threadpool(self._require, conversation_id)
        model, _ = await self.chat_model()
        previous = row["title_source"]

        def mark(source: str, only_if: str | None = None) -> None:
            with self._db.transaction() as conn:
                if only_if is None:
                    conn.execute("UPDATE conversations SET title_source = ? WHERE id = ?", (source, conversation_id))
                else:
                    conn.execute("UPDATE conversations SET title_source = ? WHERE id = ? AND title_source = ?",
                                 (source, conversation_id, only_if))

        await run_in_threadpool(mark, "auto")
        self._title_attempts.pop(conversation_id, None)
        task = self.request_title(conversation_id, model)
        title = await task if task is not None else None
        if title is None:
            await run_in_threadpool(mark, previous, "auto")  # nothing usable: the title stays as it was
        return title

    def _title_material(self, conversation_id: str) -> tuple[str, dict[str, Any] | None, str] | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT title_source FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
            if row is None or row["title_source"] != "auto":
                return None
            rows = conn.execute("SELECT role, content, quote, status FROM messages WHERE conversation_id = ? ORDER BY seq LIMIT 16",
                                (conversation_id,)).fetchall()
        for index, message in enumerate(rows):
            quote = loads(message["quote"], None) if message["role"] == "user" else None
            if message["role"] != "user" or not is_meaningful(message["content"], quote):
                continue
            reply = next((m["content"] for m in rows[index + 1:] if m["role"] == "assistant" and m["status"] == "complete"), "")
            return message["content"], quote, reply
        return None

    async def _write_title(self, conversation_id: str, model: str) -> str | None:
        material = await run_in_threadpool(self._title_material, conversation_id)
        if material is None:
            return None
        question, quote, reply = material
        settings = await run_in_threadpool(self._settings.get)
        answer_start = " ".join(re.sub(r"\[\d{1,2}\]", "", reply).split())[:600]
        lines = [f"Question: {' '.join(question.split())[:600]}"]
        if quote is not None:
            items = quote.get("items") or [quote]
            lines.append(f"Selected passage: {' '.join(' '.join(str(item.get('text', '')) for item in items).split())[:400]}")
        if answer_start:
            lines.append(f"Answer: {answer_start}")
        try:
            raw = await self.complete_json(model, [{"role": "system", "content": TITLE_SYSTEM},
                                                   {"role": "user", "content": "\n\n".join(lines)}],
                                           TITLE_SCHEMA, settings=settings, max_tokens=40, timeout=45)
            data = json.loads(raw)
            title = clean_model_title(data.get("title") if isinstance(data, dict) else None)
            if title:
                with self._db.connect() as conn:
                    names = [row["title"] for row in conn.execute(
                        "SELECT d.title FROM conversation_documents c JOIN documents d ON d.id = c.document_id WHERE c.conversation_id = ?",
                        (conversation_id,))]
                title = repair_title(title, " ".join([question, str((quote or {}).get("text", "")), *names]))
                title = restore_names(title, "\n".join(lines))
        except (OllamaError, ValueError):
            title = None
        if not title:
            return None

        def store() -> bool:
            with self._db.transaction() as conn:
                # Renamed meanwhile? The user's title wins.
                return conn.execute("UPDATE conversations SET title = ?, title_source = 'model' WHERE id = ? AND title_source = 'auto'",
                                    (title, conversation_id)).rowcount == 1

        return title if await run_in_threadpool(store) else None

    async def _respond(self, conversation_id: str, assistant_id: str, seq: int, question: str,
                       documents: list[dict[str, Any]], settings: Settings,
                       quote: dict[str, Any] | None = None,
                       view: dict[str, Any] | None = None,
                       views: list[dict[str, Any] | None] | None = None,
                       chosen_thinking: str = "off") -> AsyncIterator[dict[str, Any]]:
        mode = "documents" if documents else "general"
        recap = quote is None and bool(_RECAP_REQUEST.search(question))
        if recap:
            mode = "general"
        collection = quote["items"] if quote is not None and quote.get("kind") == "set" else None
        pictures = view is not None or any(item is not None for item in views or [])
        reasoning, thought_ms = "", None
        thought_from: float | None = None
        notices: list[dict[str, Any]] = []
        if recap:
            notices.append({"code": "conversation_recap"})
        sources: list[dict[str, Any]] = []
        mixed_ids: list[str] | None = None
        content = ""
        finished = False
        model: str | None = None
        supporting: list[dict[str, Any]] = []
        try:
            if quote is None and documents and self._figures is not None and not recap and figures.wants_overview(question):
                yield {"type": "status", "stage": "finding_figures"}
                rows = await run_in_threadpool(self._figures.candidates, documents)
                selected_figures = figures.overview(rows, documents)
                sources = [_figure_source(n, item, None) for n, item in enumerate(selected_figures, 1)]
                for source in sources:
                    source.pop("found_by", None)
                for doc in documents:
                    scanned, pages = await run_in_threadpool(self._figures.coverage, doc["id"])
                    if 0 < scanned < pages:
                        notices.append({"code": "figures_partial_scan", "document_id": doc["id"],
                                        "document_title": doc["title"], "count": scanned})
                answer = ("Here are representative figures from the scanned pages. Open any figure to view it in context."
                          if sources else "No figures were found on the scanned pages of the attached documents.")
                message = await run_in_threadpool(lambda: self._finish(
                    assistant_id, conversation_id, content=answer, status="complete", mode=mode,
                    model=None, sources=sources, notices=notices))
                finished = True
                yield {"type": "done", "message": message}
                return
            if view is not None and quote is not None and self._pictures is not None and figures.wants_similar(question):
                message = await run_in_threadpool(self._similar_answer, assistant_id, conversation_id, quote, view, documents)
                finished = True
                yield {"type": "done", "message": message}
                return
            cloud = self.vision.reference if pictures else self.generation.reference
            try:
                installed = [] if cloud else await run_in_threadpool(self._ollama.list_models)
            except OllamaError as exc:
                yield self._failure(assistant_id, conversation_id, exc.code, exc.message, notices, sources)
                finished = True
                return
            if pictures and not cloud:
                async for found in self.vision_model(installed, settings):
                    if "checking" in found:
                        yield {"type": "status", "stage": "checking_vision", "model": found["checking"]}
                    else:
                        model = found["model"]
            else:
                model = cloud or pick_chat_model(installed, settings.chat_model)
            if model is None:
                code = "chat_model_missing" if settings.chat_model else "no_chat_model"
                message = (f"The selected model {settings.chat_model} is not installed. Choose another in Settings."
                           if settings.chat_model else "No chat model is installed in Ollama. Install one from Settings.")
                yield self._failure(assistant_id, conversation_id, code, message, notices, sources)
                finished = True
                return

            history = await run_in_threadpool(self._history, conversation_id, seq)
            if collection is not None:
                # Only what the user collected, numbered in the order chosen: no library search is added.
                titles = {doc["id"]: doc["title"] for doc in documents}
                kinds = [item is not None for item in views or []]
                if any(kinds) and not all(kinds) and evidence.wants_separate_summary(question):
                    sources, _, _ = evidence.build(question, collection, views or [], titles)
                    yield {"type": "start", "message_id": assistant_id, "mode": mode, "model": model, "sources": sources,
                           "notices": notices, "thinking": False}
                    answer = []
                    for number, (source, supplied) in enumerate(zip(sources, views or []), 1):
                        if supplied is None:
                            text_excerpt = normalize_citations(source["text"], 0)[0]
                            excerpt = text_excerpt[:500] + ("…" if len(text_excerpt) > 500 else "")
                            source["cited"] = True
                            answer.append(f"**Selected passage** [{number}]: “{excerpt}”")
                            continue
                        yield {"type": "status", "stage": "examining_figures", "model": model,
                               "step": sum(kinds[:number]), "steps": sum(kinds)}
                        reply = await self.complete_json(
                            model, [{"role": "system", "content": figures.EXAMINE_SYSTEM},
                                    {"role": "user", "content": figures.examine_prompt(question, "", supplied["text"]),
                                     "images": [supplied["image"]]}],
                            None, settings=settings, max_tokens=160, timeout=120, temperature=0.1)
                        observation = normalize_citations(" ".join(reply.split()), 0)[0]
                        source.update(viewed=bool(observation), cited=bool(observation),
                                      text=observation or "Selected region")
                        if observation:
                            source["observation"] = observation
                            answer.append(f"**Picture {sum(kinds[:number])}**: {observation} [{number}]")
                        else:
                            answer.append(f"**Picture {sum(kinds[:number])}**: No description was returned.")
                    message = await run_in_threadpool(lambda: self._finish(
                        assistant_id, conversation_id, content="\n\n".join(answer), status="complete",
                        mode=mode, model=model, sources=sources, notices=notices))
                    finished = True
                    yield {"type": "done", "message": message}
                    return
                if any(kinds) and not all(kinds):
                    mixed_ids = evidence.citation_ids(kinds)
                    notices.append({"code": "mixed_citation_review"})
                sources, prompt, images = evidence.build(question, collection, views or [], titles, mixed_ids)
                system = evidence.SET_SYSTEM if mixed_ids is None else evidence.MIXED_SET_SYSTEM
                messages = [{"role": "system", "content": system}, *history,
                            {"role": "user", "content": prompt, **({"images": images} if images else {})}]
            elif view is not None:
                # A question about a figure: the model gets that region and the text on its page, not a library search.
                title = next((doc["title"] for doc in documents if doc["id"] == quote["document_id"]), "")
                sources, page_text = _visual_sources(quote["document_id"], title, quote["page"], view)
                messages = [{"role": "system", "content": VISUAL_SYSTEM}, *history,
                            {"role": "user", "content": _visual_prompt(question, title, quote["page"], view, page_text),
                             "images": [view["image"]]}]
            elif mode == "documents":
                searchers = [] if settings.keyword_only else await run_in_threadpool(self._retriever.models)
                embedder = "" if settings.keyword_only else await run_in_threadpool(active_model, self._db, searchers, settings.embedding_model)
                searchable = [doc for doc in documents if doc["status"] == "ready" and doc["chunk_count"] > 0
                              and (settings.keyword_only or (settings.embedding_model or "").startswith(("cloud:", "onnx:"))
                                   or (embedder is not None and doc["embedding_model"] == embedder))]
                for doc in documents:
                    if doc in searchable:
                        continue
                    if doc["status"] in {"queued", "processing"} or (doc["status"] == "ready" and doc["chunk_count"] > 0):
                        reason = "processing"
                    elif doc["status"] == "ready":
                        reason = "no_text"
                    else:
                        reason = "unavailable"
                    notices.append({"code": f"document_{reason}", "document_id": doc["id"], "document_title": doc["title"]})
                if not searchable:
                    finished = True
                    content = _not_searchable_message(documents, notices)
                    message = await run_in_threadpool(lambda: self._finish(
                        assistant_id, conversation_id, content=content, status="complete", mode=mode, model=None,
                        sources=[], notices=notices + [{"code": "no_searchable_documents"}]))
                    yield {"type": "done", "message": message}
                    return
                queries = [question]
                previous = next((turn["content"] for turn in reversed(history) if turn["role"] == "user"), None)
                if previous and len(question.split()) <= 14:
                    queries.append(f"{previous}\n{question}")
                compare_documents = quote is None and len(searchable) > 1 and bool(re.search(
                    r"(?i)\b(?:compare|contrast|each|both)\b", question))
                try:
                    hits = await run_in_threadpool(self._retriever.search, queries, searchable, embedder,
                                                   settings.sources_per_answer, subject_queries=compare_documents)
                except OllamaError as exc:
                    yield self._failure(assistant_id, conversation_id, exc.code, exc.message, notices, sources, mode, model)
                    finished = True
                    return
                if quote is not None:
                    # The selected passage is always excerpt [1]; retrieved context follows it.
                    title = next((doc["title"] for doc in documents if doc["id"] == quote["document_id"]), "")
                    pinned = Hit(0, quote["document_id"], title, quote["page"], quote["text"], quote["rects"], 1.0)
                    key = " ".join(quote["text"].split()).casefold()
                    hits = [pinned] + [hit for hit in hits if " ".join(hit.text.split()).casefold() not in key
                                       and key not in " ".join(hit.text.split()).casefold()]
                chosen: list[dict[str, Any]] = []
                observations: dict[int, str] = {}
                asked_for_figures = quote is None and self._figures is not None and figures.wants_figures(question)
                visual = await run_in_threadpool(self._pictures.usable) if self._pictures is not None and not settings.keyword_only else None
                pending_figures = False
                if asked_for_figures:
                    async for event in self._find_figures(question, searchable, embedder, hits, installed, searchers, settings,
                                                          chosen, observations, notices, visual):
                        yield event
                    pending_figures = any(notice["code"] == "figures_index_pending" for notice in notices)
                    if figures.wants_subject_gallery(question) and (chosen or pending_figures):
                        sources = [_figure_source(n, item, None) for n, item in enumerate(chosen, 1)]
                        message = await run_in_threadpool(lambda: self._finish(
                            assistant_id, conversation_id,
                            content="Open a matching figure to see it in the PDF." if chosen else PICTURES_PREPARING,
                            status="complete", mode=mode, model=None, sources=sources, notices=notices))
                        finished = True
                        yield {"type": "done", "message": message}
                        return
                elif quote is None and visual is not None and not figures.declines_figures(question):
                    supporting = await run_in_threadpool(self._related_figures, question, searchable, embedder, hits, visual)
                figure_chars = sum(len(_figure_entry(0, item, observations.get(index))) + 80 for index, item in enumerate(chosen))
                hits = _fit_budget(hits, settings, history, figure_chars)
                if settings.keyword_only and not hits and not chosen:
                    message = await run_in_threadpool(lambda: self._finish(
                        assistant_id, conversation_id, content="No matching passages. Try words from the document.",
                        status="complete", mode=mode, model=None, sources=[], notices=notices))
                    finished = True
                    yield {"type": "done", "message": message}
                    return
                sources = [_source_payload(index + 1, hit) for index, hit in enumerate(hits)]
                entries = []
                for index, item in enumerate(chosen):
                    sources.append(_figure_source(len(hits) + index + 1, item, observations.get(index)))
                    entries.append(_figure_entry(len(hits) + index + 1, item, observations.get(index)))
                nothing = (PICTURES_PREPARING_NOTE if pending_figures
                           else NO_MATCH_NOTE if any(n["code"] == "no_matching_figure" for n in notices) else NO_FIGURES_NOTE)
                prompt = _grounded_prompt(question, searchable, hits, quote is not None,
                                          "\n\n".join(entries) if entries else nothing if asked_for_figures else "",
                                          group_documents=compare_documents)
                messages = [{"role": "system", "content": GROUNDED_SYSTEM + (FIGURE_NOTE if entries else "")}, *history,
                            {"role": "user", "content": prompt}]
            else:
                system = RECAP_SYSTEM if recap else GENERAL_SYSTEM
                if recap and not history:
                    message = await run_in_threadpool(lambda: self._finish(
                        assistant_id, conversation_id, content="There is no earlier conversation to recap.",
                        status="complete", mode=mode, model=None, sources=[], notices=notices))
                    finished = True
                    yield {"type": "done", "message": message}
                    return
                if not cloud and not recap and settings.memory_enabled and self._memory is not None:
                    # Memory is only ever given to answers that are not grounded in documents.
                    remembered = await run_in_threadpool(self._memory.for_prompt)
                    if remembered:
                        system += MEMORY_BLOCK + "\n".join(f"- {entry}" for entry in remembered)
                        notices.append({"code": "memory_included", "count": len(remembered)})
                messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": question}]

            await self._learn_thinking(installed, [model])
            think = thinking.resolve(chosen_thinking, self._think_values.get(model, []))
            yield {"type": "start", "message_id": assistant_id, "mode": mode, "model": model, "sources": sources,
                   "notices": notices, "thinking": thinking.is_on(think)}
            options = {"temperature": settings.temperature if mode == "general" else min(settings.temperature, 0.3),
                       "num_ctx": settings.context_window,
                       "num_predict": settings.max_answer_tokens + (thinking.BUDGET if thinking.is_on(think) else 0)}
            try:
                await asyncio.wait_for(self._slots.acquire(), timeout=180)
            except asyncio.TimeoutError:
                yield self._failure(assistant_id, conversation_id, "busy", "Another answer is still being written. Try again shortly.",
                                    notices, sources, mode, model)
                finished = True
                return
            # The model stream runs in its own task and hands events over a queue.
            # Stopping (browser gone), the total deadline (model load, prompt and
            # every token) and server shutdown all cancel that task, which closes
            # the HTTP stream and makes Ollama stop generating. Nothing here
            # awaits during cancellation, so the slot is always released.
            loop = asyncio.get_running_loop()
            self._loop = loop
            queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

            async def produce() -> None:
                try:
                    async for item in self._stream(model, messages, options=options,
                                                               keep_alive=settings.keep_alive, think=think):
                        queue.put_nowait(("event", item))
                    queue.put_nowait(("end", None))
                except asyncio.CancelledError:
                    queue.put_nowait(("cancelled", None))
                    raise
                except OllamaError as exc:
                    queue.put_nowait(("error", exc))
                except Exception:  # noqa: BLE001 - reported to the user without internal detail
                    log.exception("model stream failed")
                    queue.put_nowait(("error", OllamaError("model_error", "The model failed while answering.")))

            producer = loop.create_task(produce())
            reason: list[str] = []

            def interrupt(why: str) -> None:
                if not reason:
                    reason.append(why)
                producer.cancel()

            timer = loop.call_later(self._answer_timeout, interrupt, "timeout")
            self._active[producer] = interrupt
            if self._closing:
                interrupt("shutdown")
            shut_down = False
            try:
                while True:
                    kind, value = await queue.get()
                    if kind == "event":
                        if "thinking" in value:
                            # The model's own reasoning, shown apart from the answer and never fed back to it.
                            thought_from = thought_from or loop.time()
                            piece = value["thinking"][: max(0, thinking.MAX_KEPT_CHARS - len(reasoning))]
                            reasoning += piece
                            if piece:
                                yield {"type": "thinking", "text": piece}
                        elif "content" in value:
                            if thought_from is not None and thought_ms is None:
                                thought_ms = int((loop.time() - thought_from) * 1000)
                                await run_in_threadpool(self._keep_thinking, assistant_id, reasoning, thought_ms)
                            content += value["content"]
                            # A mixed reply is still streamed, but unparsed model markers cannot
                            # become clickable numbers in Markdown, even across token boundaries.
                            delta = value["content"]
                            if mixed_ids is not None:
                                delta = delta.replace("[", "［")
                            yield {"type": "delta", "text": delta}
                        elif value.get("done"):
                            if value.get("done_reason") == "length":
                                notices.append({"code": "answer_truncated"})
                            tokens_in = value.get("input_tokens", value.get("prompt_eval_count"))
                            tokens_out = value.get("output_tokens", value.get("eval_count"))
                            if all(type(count) is int and count >= 0 for count in (tokens_in, tokens_out)):
                                notices.append({"code": "token_usage", "message": f"{tokens_in} input, {tokens_out} output tokens"})
                    elif kind == "end":
                        break
                    elif kind == "error":
                        raise value
                    elif reason and reason[0] == "timeout":
                        minutes = max(1, round(self._answer_timeout / 60))
                        raise OllamaError("answer_timeout", f"The answer took longer than {minutes} minute"
                                          f"{'s' if minutes != 1 else ''} and was stopped.")
                    else:
                        shut_down = True
                        break
            finally:
                timer.cancel()
                self._active.pop(producer, None)
                if not producer.done():
                    producer.cancel()
                self._slots.release()
            if thought_from is not None and thought_ms is None:
                thought_ms = int((loop.time() - thought_from) * 1000)
            if reasoning:
                await run_in_threadpool(self._keep_thinking, assistant_id, reasoning, thought_ms)
            if shut_down:
                return  # saved as "stopped" with its partial text by the outer finally

            final, cited = (normalize_citations(content.strip(), len(sources)) if mixed_ids is None
                            else evidence.resolve_mixed_citations(content, mixed_ids, sources))
            if mixed_ids is None and mode == "documents" and not pictures:
                final, cited = verify_answer(final, sources, question, documents)
            for source in sources:
                source["cited"] = source["n"] in cited
            for source in sources:
                if source.get("kind") == "figure" and not source.get("auto"):
                    source["viewed"] = True  # this exact region was given to the model, cited in its words or not
            if pictures:
                pass
            elif mode == "documents" and sources and not cited:
                # An honest "not covered" answer has nothing to cite; anything else uncited is flagged.
                notices.append({"code": "not_covered" if is_abstention(final) else "no_citations"})
            offered = [source for source in sources if source.get("auto")]
            # Related pictures join a finished answer only. The model never saw them, so they carry no
            # citation, and an answer saying the documents do not cover the question gets none.
            related = [] if is_abstention(final) else [
                {**_figure_source(len(sources) + index + 1, item, None), "supporting": True, "extra": False}
                for index, item in enumerate(supporting)]
            if offered:
                # Asked for one thing, the pictures the answer used are shown and the others stay a click away.
                several = figures.wants_several(question)
                for source in offered:
                    source["extra"] = not (several or source["cited"])
                if all(source["extra"] for source in offered):
                    # None was cited: show the one the finished answer is most plainly about.
                    best_match(content, offered)["extra"] = False
            if not final:
                empty = ("The model used its whole length limit on thinking and wrote no answer. Raise Length limit in "
                         "Settings, or turn thinking off." if reasoning else "The model returned an empty answer.")
                yield self._failure(assistant_id, conversation_id, "empty_answer", empty,
                                    notices, sources, mode, model)
                finished = True
                return
            message = await run_in_threadpool(lambda: self._finish(
                assistant_id, conversation_id, content=final, status="complete", mode=mode, model=model,
                sources=sources + related, notices=notices, error_code=None))
            finished = True
            yield {"type": "done", "message": message}
        except OllamaError as exc:
            finished = True
            if mixed_ids is not None:
                content, cited = evidence.resolve_mixed_citations(content, mixed_ids, sources)
                for source in sources:
                    source["cited"] = source["n"] in cited
            yield self._failure(assistant_id, conversation_id, exc.code, exc.message, notices, sources, mode, model, content)
        finally:
            if not finished:
                # Stopped by the user, the browser went away, or the server is shutting down.
                if reasoning:
                    if thought_from is not None and thought_ms is None:
                        thought_ms = int((asyncio.get_running_loop().time() - thought_from) * 1000)
                    self._keep_thinking(assistant_id, reasoning, thought_ms)
                partial, cited = (normalize_citations(content.strip(), len(sources)) if mixed_ids is None
                                  else evidence.resolve_mixed_citations(content, mixed_ids, sources))
                for source in sources:
                    source["cited"] = source["n"] in cited
                self._finish(assistant_id, conversation_id, content=partial, status="stopped", mode=mode, model=model,
                             sources=sources, notices=notices)

    def _related_figures(self, question: str, documents: list[dict[str, Any]], embedder: str, hits: list[Hit],
                         visual: dict[str, str]) -> list[dict[str, Any]]:
        """Pictures worth adding to an answer that did not ask for any. Never delays or fails the answer
        it would illustrate."""
        calibration = self._pictures.calibration(visual) if self._pictures is not None else None
        if calibration is None or self._figures is None or figures.is_lookup(question):
            return []
        try:
            # Only documents already prepared: an ordinary question never waits for a document to be read.
            ready = [doc for doc in documents if self._figures.listed(doc["id"])]
            ranked = self._figures.retrieve(question, ready, embedder, hits, visual) if ready else []
        except (OllamaError, LibraryError) as exc:
            log.warning("related pictures were left out: %s", exc.code)
            return []
        return figures.select(ranked, question, asked=False, calibration=calibration)

    def _similar_answer(self, assistant_id: str, conversation_id: str, quote: dict[str, Any], view: dict[str, Any],
                        documents: list[dict[str, Any]]) -> dict[str, Any]:
        """Pictures that look like the selected one, listed by the application itself: pixels are
        compared with pixels, no model looks at anything or writes a word."""
        found: list[dict[str, Any]] = []
        visual = self._pictures.usable()
        calibration = self._pictures.calibration(visual)
        content = SIMILAR_NEEDS_SEARCH
        notices = [{"code": "similar_pictures"}]
        if visual is not None and calibration is not None and self._figures is not None:
            try:
                ready = [doc for doc in documents if doc["status"] == "ready" and self._figures.listed(doc["id"])]
                # Rendered again exactly as indexed figures are: a picture query at another size is a
                # different input (measured: 896 px scored 0.84 where 512 px scores 0.92).
                query = self._visuals.region(quote["document_id"], quote["page"], quote["rects"][0], CROP_SIDE, False,
                                             quote.get("shape"))["image"]
                found = self._figures.similar(query, ready, visual,
                                              {"document_id": quote["document_id"], "page": quote["page"], "rect": view["rect"]},
                                              calibration.similar)
                content = SIMILAR_FOUND if found else SIMILAR_NONE
                if not found and self._pictures.preparing({doc["id"] for doc in documents}, visual, []):
                    content = PICTURES_PREPARING
                    notices.append({"code": "figures_index_pending"})
            except (OllamaError, LibraryError) as exc:
                log.warning("similar pictures could not be found: %s", exc.code)
                content = SIMILAR_FAILED
        sources = [{**_figure_source(index + 1, item, None), "supporting": True, "extra": False, "cited": True}
                   for index, item in enumerate(found)]
        if found:
            content += "\n\n" + "\n".join(f"- {source['document_title']}, page {source['page']} [{source['n']}]" for source in sources)
        return self._finish(assistant_id, conversation_id, content=content, status="complete", mode="documents", model=None,
                            sources=sources, notices=notices, error_code=None)

    async def _find_figures(self, question: str, documents: list[dict[str, Any]], embedder: str, hits: list[Hit],
                            installed: list[Any], embedding_models: list[Any], settings: Settings, chosen: list[dict[str, Any]],
                            observations: dict[int, str], notices: list[dict[str, Any]],
                            visual: dict[str, str] | None = None) -> AsyncIterator[dict[str, Any]]:
        """Choose the figures for a question and have a vision model look at the first few, one at a time.

        Fills ``chosen`` and ``observations``. A figure that cannot be examined is still shown, and is
        never described as examined.
        """
        yield {"type": "status", "stage": "finding_figures"}
        ranked = await run_in_threadpool(self._figures.retrieve, question, documents, embedder, hits, visual)
        calibration = self._pictures.calibration(visual) if self._pictures is not None else None
        chosen.extend(figures.select(ranked, question, asked=True, calibration=calibration))
        for document in documents:
            scanned, total = await run_in_threadpool(self._figures.coverage, document["id"])
            if total > scanned > 0:
                notices.append({"code": "figures_partial_scan", "document_id": document["id"], "document_title": document["title"],
                                "count": scanned})
        if not chosen:
            ids = {doc["id"] for doc in documents}
            pending = self._pictures is not None and await run_in_threadpool(self._pictures.preparing, ids, visual, embedding_models)
            notices.append({"code": "figures_index_pending" if pending else "no_matching_figure" if ranked else "no_figures_found"})
            return
        if figures.wants_subject_gallery(question) or not installed:
            return
        vision: str | None = None
        try:
            async for found in self.vision_model(installed, settings):
                if "checking" in found:
                    yield {"type": "status", "stage": "checking_vision", "model": found["checking"]}
                else:
                    vision = found["model"]
        except OllamaError as exc:
            if exc.code != "vision_unavailable":
                raise
            notices.append({"code": "figures_not_examined", "message": exc.message})
            return
        looking = chosen[: figures.EXAMINED]
        for index, item in enumerate(looking):
            yield {"type": "status", "stage": "examining_figures", "model": vision, "step": index + 1, "steps": len(looking)}
            try:
                view = await run_in_threadpool(self._visuals.region, item["document_id"], item["page"], item["rect"],
                                               evidence.IMAGE_SIDE, False, item.get("shape"))
                reply = await self.complete_json(
                    vision, [{"role": "system", "content": figures.EXAMINE_SYSTEM},
                             {"role": "user", "content": figures.examine_prompt(
                                 question, "" if item.get("shared_caption") else view["caption"] or item["caption"], view["text"]),
                              "images": [view["image"]]}],
                    None, settings=settings, max_tokens=220, timeout=150, temperature=0.1)
            except LibraryError:
                continue
            except OllamaError as exc:
                if exc.code in {"shutting_down", "cancelled", "ollama_unreachable"}:
                    raise
                notices.append({"code": "figure_not_read", "message": exc.message, "count": item["page"]})
                continue
            seen = " ".join(reply.split())[:700]
            if seen:
                observations[index] = seen

    def _keep_thinking(self, message_id: str, reasoning: str, milliseconds: int | None) -> None:
        staged = self._staged.get(message_id)
        if staged is not None:
            staged.update(thinking=reasoning, thinking_ms=milliseconds)
            return
        with self._db.transaction() as conn:
            conn.execute("UPDATE messages SET thinking = ?, thinking_ms = ? WHERE id = ?", (reasoning, milliseconds, message_id))

    def _failure(self, assistant_id: str, conversation_id: str, code: str, message: str, notices: list[dict[str, Any]],
                 sources: list[dict[str, Any]], mode: str | None = None, model: str | None = None,
                 content: str = "") -> dict[str, Any]:
        stored = self._finish(assistant_id, conversation_id, content=content.strip(), status="failed", error_code=code,
                              notices=notices + [{"code": "error", "message": message}], sources=sources,
                              **({"mode": mode} if mode else {}), **({"model": model} if model else {}))
        return {"type": "error", "code": code, "message": message, "message_record": stored}


def _not_searchable_message(documents: list[dict[str, Any]], notices: list[dict[str, Any]]) -> str:
    processing = [n["document_title"] for n in notices if n["code"] == "document_processing"]
    no_text = [n["document_title"] for n in notices if n["code"] == "document_no_text"]
    parts = []
    if processing:
        parts.append("Still preparing for search: " + ", ".join(processing) + ".")
    if no_text:
        parts.append("No searchable text (possibly scanned): " + ", ".join(no_text) + ".")
    unavailable = [n["document_title"] for n in notices if n["code"] == "document_unavailable"]
    if unavailable:
        parts.append("Could not be read: " + ", ".join(unavailable) + ".")
    body = " ".join(parts) or "The attached documents cannot be searched yet."
    return ("I can't answer from the attached documents yet. " + body +
            " Ask again when they are ready, or remove them from the conversation for a general answer.")


def _fit_budget(hits: list[Hit], settings: Settings, history: list[dict[str, str]], reserved_chars: int = 0) -> list[Hit]:
    """Keep the top passages that fit the model's context window."""
    history_chars = sum(len(turn["content"]) for turn in history)
    budget_tokens = settings.context_window - settings.max_answer_tokens - 700 - history_chars // 3
    budget_chars = max(1200, int(budget_tokens * 3.2) - reserved_chars)
    kept: list[Hit] = []
    used = 0
    for hit in hits:
        cost = len(hit.text) + 80
        if kept and used + cost > budget_chars:
            break
        kept.append(hit)
        used += cost
    return kept


def _grounded_prompt(question: str, documents: list[dict[str, Any]], hits: list[Hit], quoted: bool = False,
                     figure_entries: str = "", *, group_documents: bool = False) -> str:
    names = "; ".join(f"“{doc['title']}”" for doc in documents)
    lines = [f"Attached documents: {names}", "", "Excerpts:"]
    if group_documents and hits:
        groups: dict[str, list[str]] = {}
        for index, hit in enumerate(hits, start=1):
            if hit.document_id not in groups:
                groups[hit.document_id] = [f"Document: “{hit.document_title}”"]
            groups[hit.document_id].extend((f"[{index}] “{hit.document_title}”, page {hit.page}:", hit.text, ""))
        for group in groups.values():
            lines.extend(group)
    else:
        for index, hit in enumerate(hits, start=1):
            lines.extend((f"[{index}] “{hit.document_title}”, page {hit.page}:", hit.text, ""))
    if not hits:
        lines.append("(No excerpts matched this question.)")
        lines.append("")
    if figure_entries:
        lines.append(figure_entries)
        lines.append("")
    if quoted and hits:
        # The selected passage is repeated right before the question: small models
        # otherwise answer that no passage was given (measured with gemma4:e2b).
        lines.append(f"The user selected this passage (excerpt [1], page {hits[0].page}):")
        lines.append(f"“{hits[0].text}”")
        lines.append("")
    if figure_entries and len(documents) > 1:
        # Restated beside the question: otherwise a small model asked which "two documents" were meant.
        lines.append(f"In the question, words such as “these documents” mean all {len(documents)} attached documents: {names}.")
    elif group_documents:
        lines.append(f"The question refers to these documents: {names}.")
    lines.append(f"Question: {question}")
    return "\n".join(lines)
