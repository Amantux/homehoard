"""Rank inventory matches and decide whether we are confident enough to act.

Resolving "drill" to an item is a guess. Acting on a wrong guess is how the
wrong thing gets moved, checked out, or edited — so resolution here returns a
CONFIDENCE, not just a best hit:

* **high** — act on the single match with no further questions.
* **low**  — hand back the top few candidates so the caller can ask which was
  meant. Callers must not act on a low-confidence result.

Ranking looks at labels, description and notes, not just the name, so "power
tools" or "warranty" finds things that only say so in their labels — and
``matched_on`` records WHY something matched so a caller can explain it.

Candidates carry **where** the thing lives, because location is the strongest
real-world disambiguator in an inventory: "Drill (power tools) — Garage" versus
"Drill bits (consumables) — Workshop" is a choice a person can actually make,
where two similar names alone are not.

This module is the single implementation of that policy. The MCP server and the
Home Assistant integration are separate processes, so they consume it through
the ``/resolve`` endpoint rather than importing it — the logic still lives in
exactly one place.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

# Score tiers. The gaps are deliberately wide so a stronger KIND of match always
# beats a weaker one regardless of how many weak matches pile up: an exact name
# outranks any prefix, a prefix outranks a bare substring, and a name match of
# any kind outranks label/description evidence.
SCORE_EXACT_NAME = 100
SCORE_NAME_PREFIX = 70
SCORE_NAME_CONTAINS = 50
SCORE_EXACT_LABEL = 40
SCORE_LABEL_CONTAINS = 25
SCORE_DESCRIPTION = 10

# "High confidence" means one of:
#   * a unique exact name match (handled below), or
#   * the top hit is at least a name-prefix match AND clears the runner-up by a
#     full tier.
# STRONG_SCORE is the prefix tier because a substring-only top hit ("drill"
# inside "Cordless Drill Charger") is genuinely weak evidence of intent.
# DOMINANCE_MARGIN of one tier means "Drill Press" (prefix, 70) wins over items
# merely labelled drill (25), while "Drill" vs "Drill bits" stays ambiguous —
# which it is.
STRONG_SCORE = SCORE_NAME_PREFIX
DOMINANCE_MARGIN = 30

MAX_CANDIDATES = 5
DESCRIPTION_SNIPPET = 140


def score_match(query: str, name: str, labels=None, description: str = ""):
    """``(score, matched_on)`` for one row against a query.

    ``matched_on`` is ``"name"``, ``"label"``, ``"description"``, or None when
    nothing matched (or the query is empty, where everything ties at 0).
    """
    q = (query or "").strip().casefold()
    if not q:
        return 0, None

    name_cf = (name or "").strip().casefold()
    if name_cf == q:
        return SCORE_EXACT_NAME, "name"
    if name_cf.startswith(q):
        return SCORE_NAME_PREFIX, "name"
    if q in name_cf:
        return SCORE_NAME_CONTAINS, "name"

    label_names = [str(lbl or "").strip().casefold() for lbl in (labels or [])]
    if any(lbl == q for lbl in label_names):
        return SCORE_EXACT_LABEL, "label"
    if any(q in lbl for lbl in label_names):
        return SCORE_LABEL_CONTAINS, "label"

    if q in (description or "").casefold():
        return SCORE_DESCRIPTION, "description"
    return 0, None


def _from_dict(row):
    """``(name, labels, description)`` from a serialized row.

    Labels may be objects (``{"name": ...}``) or plain strings. Description
    folds in notes so a match on either is found — both are free text the user
    wrote about the thing.
    """
    labels = row.get("labels") or []
    names = [lbl.get("name") if isinstance(lbl, dict) else lbl for lbl in labels]
    text = " ".join(str(row.get(k) or "") for k in ("description", "notes"))
    return row.get("name"), names, text


def rank(rows, query: str, *, get=None):
    """Sort ``rows`` best-match first, returning ``[(row, score, matched_on)]``.

    ``get(row) -> (name, labels, description)`` adapts whatever shape the caller
    holds; the default reads dict keys. Ties fall back to name order so results
    are stable rather than arbitrary.
    """
    get = get or _from_dict
    scored = []
    for row in rows:
        name, labels, description = get(row)
        score, matched_on = score_match(query, name, labels, description)
        scored.append((row, score, matched_on, (name or "").casefold()))
    scored.sort(key=lambda item: (-item[1], item[3]))
    return [(row, score, matched_on) for row, score, matched_on, _ in scored]


def is_confident(ranked) -> bool:
    """Whether the top of a ranked list is a safe single answer.

    True when there is only one match, when exactly one match is an exact name
    hit, or when the leader is a strong match that clears the runner-up by a
    tier. Everything else is a coin-flip and must be disambiguated.
    """
    if not ranked:
        return False
    if len(ranked) == 1:
        return True
    exact = [item for item in ranked if item[1] == SCORE_EXACT_NAME]
    if len(exact) == 1:
        return True
    if exact:
        return False  # several things share a name — never guess between them
    top, second = ranked[0][1], ranked[1][1]
    return top >= STRONG_SCORE and (top - second) >= DOMINANCE_MARGIN


# How alike two word stems must be (difflib ratio) for one to be a typo of the other,
# and the shortest stem worth guessing about: "tap" is one letter from too many words.
_TYPO_RATIO = 0.8
_TYPO_MIN = 4
MAX_NEAR = 3


def _stem(word: str) -> str:
    """Singular and plural to one stem: battery, batteries, batterys -> batter."""
    word = word[:-1] if len(word) > 3 and word.endswith("s") else word
    for end in ("ie", "y"):
        if len(word) - len(end) > 3 and word.endswith(end):
            return word[:-len(end)]
    return word


def _stems(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"\w+", (text or "").casefold())]


def near(query: str, rows, limit: int = MAX_NEAR) -> list:
    """The rows whose NAME is a likely typo away from ``query``, best first: every word
    of the query is close to a word of the name. Only a question to ask ("did you mean
    …?"), never a match to act on. ``rows`` must already be what the caller may see."""
    wanted = _stems(query)
    if not wanted:
        return []
    rows = [(row, _stems(row["name"])) for row in rows]
    scores: list[dict[str, float]] = []
    for want in wanted:
        matcher = SequenceMatcher(b=want, autojunk=False)
        close: dict[str, float] = {}
        # Each distinct word once: a big inventory repeats the same few words.
        for word in {w for _, words in rows for w in words}:
            if word == want:
                close[word] = 1.0
            elif min(len(word), len(want)) >= _TYPO_MIN:
                matcher.set_seq1(word)
                if (matcher.real_quick_ratio() >= _TYPO_RATIO
                        and matcher.ratio() >= _TYPO_RATIO):
                    close[word] = matcher.ratio()
        scores.append(close)
    hits = []
    for row, words in rows:
        best = [max((close.get(w, 0.0) for w in words), default=0.0) for close in scores]
        if all(best):
            hits.append((-sum(best), (row["name"] or "").casefold(), row["id"], row))
    return [hit[3] for hit in sorted(hits, key=lambda h: h[:3])[:limit]]


# "where are my batteries?" -> "batteries". Only the words around the name go, so a name
# that has one of them inside ("Lord of the Rings") stays whole. English only.
_FILLER = (r"(?:(?:where|what|who)['’]?s|where|what|which|who|how|many|much|is|are|was|were|has|have|had|"
           r"do|does|did|can(?=\s+(?:i|we|you)\b)|could|i|we|you|my|our|the|a|an|any|some|there|"
           r"find|show|tell|me|please|put|got|keep|kept|store|stored|borrowed|in)")
_LEADING = re.compile(rf"^(?:{_FILLER}\s+)+", re.IGNORECASE)
_TRAILING = frozenset("please now left kept stored do did i we you have got put keep is are".split())


def without_question(query: str) -> str:
    """The thing a question is about, or the query itself if it is not a question."""
    text = " ".join((query or "").split()).strip("?!.,;: ")
    words = _LEADING.sub("", text).split(" ")
    # A loop, not a pattern: "(\\s+word)+$" takes quadratic time on "now now now ... x".
    while len(words) > 1 and words[-1].lower() in _TRAILING:
        words.pop()
    return " ".join(words) or query


def candidate_out(row, matched_on, score=None) -> dict:
    """The shape a caller shows a user when asking which thing was meant."""
    name, labels, description = _from_dict(row)
    text = (description or "").strip()
    if len(text) > DESCRIPTION_SNIPPET:
        text = text[:DESCRIPTION_SNIPPET].rstrip() + "…"
    out = {
        "id": row.get("id"),
        "name": name,
        "labels": [lbl for lbl in labels if lbl],
        "description": text,
        # Where it lives — the disambiguator that actually settles it.
        "where": row.get("where") or "",
        "matchedOn": matched_on,
    }
    # What tells two of the same name in the same place apart.
    for key in ("quantity", "assetId", "createdAt"):
        if row.get(key) is not None:
            out[key] = row[key]
    if row.get("type"):
        out["type"] = row["type"]
    if score is not None:
        out["score"] = score
    return out


def decide(rows, query: str, limit: int = MAX_CANDIDATES) -> dict:
    """Rank ``rows`` and return a confidence decision.

    ``{"confidence": "high", "match": row, "matchedOn": ...}`` when it is safe to
    act, ``{"confidence": "low", "candidates": [...]}`` when the caller must ask,
    or ``{"confidence": "none", "candidates": []}`` when nothing matched.
    """
    ranked = [item for item in rank(rows, query) if item[1] > 0 or not query]
    if not ranked:
        return {"confidence": "none", "candidates": []}
    if is_confident(ranked):
        row, score, matched_on = ranked[0]
        return {"confidence": "high", "match": row, "matchedOn": matched_on,
                "score": score}
    return {
        "confidence": "low",
        "candidates": [
            candidate_out(row, matched_on, score)
            for row, score, matched_on in ranked[:limit]
        ],
    }
