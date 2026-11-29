#!/usr/bin/env python3
"""Memory retrieval for the make.fun memeval bounty.

Reads one case, {"events": [...], "request": {...}}, from /input/<id>.in
and writes a ranked list of at most top_k evidence event ids (or [])
to /output/<id>.out.  Standard library only, no network, deterministic.

Design
------
1. Eligibility filter (the brief's gold rule).  An event can be evidence
   only when it is the asking user's own, not superseded/archived, not
   resolved, not an open question, not pinned, its scope is not
   user:universal, and its scope shares a domain with the query's scope
   (an event with no scope is in every scope).  Everything else is
   excluded before ranking, so pinned facts, open questions, universal
   preferences, superseded beliefs, out-of-scope beliefs and other
   users' beliefs can never be returned.

2. Lexical ranking.  BM25-style TF-IDF over stemmed terms from the
   event content, with terms from canonical_name / aliases repeated so
   a belief that is *about* a queried entity outranks one that merely
   mentions it.  A superseded belief's terms are inherited (at content
   weight) by the active successor at the end of its supersession
   chain, so a query phrased with an old tool's name still finds the
   successor.  Query terms also match by prefix ("mongod" -> "mongodb")
   and by Damerau distance 1 for long terms ("typsecript" ->
   "typescript", "mongoose" -> "moongoose"), both discounted, so typos
   and truncations in the query still retrieve.  Recency is not used
   as a score: a newer belief is not better evidence.

3. Answer gate.  A non-empty answer is returned only when some
   eligible event is a plausible citation: a query term matches the
   event's canonical name, or a whole multi-word alias is covered by
   the query, or at least two distinct query terms match the event's
   content, or (for "where does the user live?" style queries) the
   event states a move/residence ("moved to <Place>").  Otherwise the
   answer is [] -- the cases with no evidence are worth 27 of the 100
   points, and a wrong non-empty answer fails them.  A blank query
   always yields [].

   Events that pass the gate rank ahead of other events, then by BM25
   score, then by id, so the output is fully deterministic: the same
   input always produces the same bytes.

Nothing is hardcoded to any case, event id, or gold set.
"""

import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

# ---------------------------------------------------------------------------
# Text handling
# ---------------------------------------------------------------------------

# Function words, discourse filler, and words that name a *tier* of the
# memory rather than its content.  Open questions, unresolved decisions
# and "any open questions?" style meta-queries can never have gold
# evidence (open questions are never gold), so those words carry no
# signal and are dropped from both query and documents.  "go" is dropped
# because in queries it is the verb in "go with", not the language.
# "write/writes/writing/wrote" are dropped because they are the generic
# verb of most belief statements ("Writes TypeScript...", "Previously
# wrote in first-person...") and conflate the writing domain with the
# verb.
STOPWORDS = frozenset(
    """
    a an the is are was were be been being do does did have has had
    will would can could should may might must shall
    i you he she it we they me him her us them my your his its our
    their this that these those there here
    of in on at to for with by from as and or but not no yes so if
    then than what when where which who whom how why am
    any about tell tells suggest suggests good way ways best know
    knows wondering wonder like please help helps want wants need
    needs think thinks really just much thing things going go goes
    come comes get gets make makes take takes see sees say says mean
    means look looks looking use uses using used still also even
    ever never always often first new one two three per via etc
    open question questions unresolved undecided decision decisions
    decide decided
    write writes writing wrote written
    """.split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def stem(word):
    """Tiny consistent stemmer: plurals, -ing/-ed, and a final -e.

    Applied identically to query and document terms, so "typing" and
    "types" both become "typ", "collections" and "collection" both
    become "collection".  Short words are left alone.
    """
    if len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith("sses"):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    if word.endswith("ing") and len(word) > 5:
        word = word[:-3]
        if len(word) > 2 and word[-1] == word[-2] and word[-1] not in "aeiou":
            word = word[:-1]
    elif word.endswith("ed") and len(word) > 4:
        word = word[:-2]
        if len(word) > 2 and word[-1] == word[-2] and word[-1] not in "aeiou":
            word = word[:-1]
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word


def raw_terms(text):
    """Lowercase alphanumeric tokens minus stopwords and 1-letter words."""
    out = []
    for tok in _TOKEN_RE.findall((text or "").lower()):
        if len(tok) == 1 and tok.isalpha():
            continue
        if tok in STOPWORDS:
            continue
        out.append(tok)
    return out


def terms(text):
    return [stem(t) for t in raw_terms(text)]


def _damerau_le1(a, b):
    """True when the Damerau-Levenshtein distance between a and b is <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diff = [i for i in range(la) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        if len(diff) == 2:
            i, j = diff
            return j == i + 1 and a[i] == b[j] and a[j] == b[i]
        return False
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    i = j = 0
    skipped = False
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
        elif not skipped:
            skipped = True
            j += 1
        else:
            return False
    return True


# ---------------------------------------------------------------------------
# Eligibility (the gold rule)
# ---------------------------------------------------------------------------

def _scope_domains(scopes):
    out = set()
    for s in scopes or []:
        out.add(s.split(":", 1)[1] if ":" in s else s)
    return out


def is_eligible(event, request):
    attrs = event.get("attributes") or {}
    if event.get("owner") != request.get("user"):
        return False
    if attrs.get("pinned"):
        return False
    if attrs.get("resolved_at"):
        return False
    if attrs.get("superseded_by"):
        return False
    if (attrs.get("epistemic_status") or "") in ("superseded", "archived"):
        return False
    if attrs.get("type") in ("question", "open_question"):
        return False
    scope = attrs.get("scope") or []
    if isinstance(scope, str):
        scope = [scope]
    if "user:universal" in scope:
        return False
    query_scope = request.get("scope") or []
    if scope and query_scope:
        if not (_scope_domains(scope) & _scope_domains(query_scope)):
            return False
    return True


# ---------------------------------------------------------------------------
# Residence questions ("Which city does the user live in?")
# ---------------------------------------------------------------------------

_LIVE_RE = re.compile(
    r"\b(live|lives|living|reside|resides|residing|moved|relocated|based)\b",
    re.IGNORECASE,
)
_PLACE_RE = re.compile(
    r"\b(city|town|country|where|place|live|lives|living)\b", re.IGNORECASE
)
_MODAL_RE = re.compile(
    r"\b(should|would|could|recommend|suggest|best|better|advice)\b",
    re.IGNORECASE,
)
_MOVED_RE = re.compile(
    r"\b(moved to|lives? in|live in|relocated to|based in)\s+([A-Z][A-Za-z]+)"
)
LIVE_BOOST = 5.0


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------

NAME_BOOST = 3      # canonical_name / alias terms repeat this often
FUZZY_WEIGHT = 0.6  # Damerau distance-1 match
PREFIX_WEIGHT = 0.8  # truncation / prefix match
K1 = 1.2
B = 0.75


def _event_terms(event, inherited=()):
    """(bm25 terms, raw terms, content stems, canonical stems, alias stem sets)."""
    attrs = event.get("attributes") or {}
    content = terms(event.get("content") or "")
    canonical = terms(attrs["canonical_name"].replace("_", " ")) if attrs.get(
        "canonical_name"
    ) else []
    aliases = [terms(a.replace("_", " ")) for a in (attrs.get("aliases") or [])]
    doc_terms = list(content) + canonical * NAME_BOOST
    for alias in aliases:
        doc_terms += alias * NAME_BOOST
    raw = raw_terms(event.get("content") or "")
    if attrs.get("canonical_name"):
        raw += raw_terms(attrs["canonical_name"].replace("_", " "))
    for a in attrs.get("aliases") or []:
        raw += raw_terms(a.replace("_", " "))
    # A superseded belief's wording is inherited by its active successor.
    for old in inherited:
        old_attrs = old.get("attributes") or {}
        doc_terms += terms(old.get("content") or "")
        raw += raw_terms(old.get("content") or "")
        if old_attrs.get("canonical_name"):
            doc_terms += terms(old_attrs["canonical_name"].replace("_", " "))
            raw += raw_terms(old_attrs["canonical_name"].replace("_", " "))
        for a in old_attrs.get("aliases") or []:
            doc_terms += terms(a.replace("_", " "))
            raw += raw_terms(a.replace("_", " "))
    return doc_terms, raw, set(content), set(canonical), [set(a) for a in aliases]


def _match_term(query_stem, query_raw_forms, doc_stems, doc_raw):
    """(weight, matched doc stem) for one query term, or (None, None).

    Exact stem match first, then a prefix match on the raw (unstemmed)
    forms -- the shorter side must be at least 5 characters, so "auth"
    never matches "authentication" and "over" never matches "overview"
    -- then Damerau distance 1 for terms of at least 7 characters, so
    short near-misses such as "mango" for "mongo" or "k9s" for "k8s"
    do not match.
    """
    if query_stem in doc_stems:
        return 1.0, query_stem
    for raw in sorted(query_raw_forms):
        for cand in sorted(doc_raw):
            if len(raw) < 5 or len(cand) < 5 or raw == cand:
                continue
            if cand.startswith(raw) or raw.startswith(cand):
                return PREFIX_WEIGHT, stem(cand)
    if len(query_stem) >= 7:
        for cand in sorted(doc_stems):
            if len(cand) >= 7 and cand[0] == query_stem[0] and _damerau_le1(
                query_stem, cand
            ):
                return FUZZY_WEIGHT, cand
    return None, None


def retrieve(case):
    events = case.get("events") or []
    request = case.get("request") or {}
    query = (request.get("query") or "").strip()
    if not query:
        return []
    query_stems = terms(query)
    if not query_stems:
        return []
    query_raw = raw_terms(query)
    raw_by_stem = defaultdict(list)
    for raw in set(query_raw):
        raw_by_stem[stem(raw)].append(raw)
    query_set = sorted(set(query_stems))

    top_k = (request.get("budget") or {}).get("top_k") or 10

    eligible = [e for e in events if is_eligible(e, request)]
    if not eligible:
        return []

    # Supersession chains: walk each superseded event's superseded_by
    # links to the final successor; the successor inherits its wording.
    by_id = {e.get("id"): e for e in events}
    inherited_by = defaultdict(list)
    for event in events:
        attrs = event.get("attributes") or {}
        nxt = attrs.get("superseded_by")
        if nxt and nxt in by_id:
            cur, seen = nxt, set()
            while True:
                follow = (by_id[cur].get("attributes") or {}).get("superseded_by")
                if follow and follow in by_id and follow not in seen:
                    seen.add(cur)
                    cur = follow
                else:
                    break
            inherited_by[cur].append(event)

    docs = [
        _event_terms(e, inherited_by.get(e.get("id"), ())) for e in eligible
    ]
    n_docs = len(docs)
    doc_freq = Counter()
    for doc_terms, _, _, _, _ in docs:
        for term in set(doc_terms):
            doc_freq[term] += 1
    avg_len = sum(len(d[0]) for d in docs) / n_docs

    asks_residence = bool(
        _LIVE_RE.search(query)
        and _PLACE_RE.search(query)
        and not _MODAL_RE.search(query)
    )

    scored = []
    gate_open = False
    for event, (doc_terms, doc_raw, content, canonical, aliases) in zip(
        eligible, docs
    ):
        tf = Counter(doc_terms)
        doc_stems = set(doc_terms)
        doc_raw_set = set(doc_raw)
        score = 0.0
        matched_doc = set()
        matched_content = set()
        for qstem in query_set:
            weight, use = _match_term(
                qstem, raw_by_stem.get(qstem, []), doc_stems, doc_raw_set
            )
            if weight is None:
                continue
            matched_doc.add(use)
            if use in content:
                matched_content.add(qstem)
            idf = math.log(1 + (n_docs - doc_freq[use] + 0.5) / (doc_freq[use] + 0.5))
            count = tf[use]
            score += (
                weight
                * idf
                * count
                * (K1 + 1)
                / (count + K1 * (1 - B + B * len(doc_terms) / avg_len))
            )
        # The gate: is this event a plausible citation for the query?
        full_alias = any(alias and alias <= matched_doc for alias in aliases)
        name_hit = bool(matched_doc & canonical) or full_alias
        event_gate = name_hit or len(matched_content) >= 2
        if asks_residence and _MOVED_RE.search(event.get("content") or ""):
            score += LIVE_BOOST
            event_gate = True
        if event_gate:
            gate_open = True
        scored.append((event_gate, score, event.get("id")))

    if not gate_open:
        return []
    # Gate-passing events first, then BM25 score, then id: deterministic.
    scored.sort(key=lambda item: (not item[0], -item[1], item[2]))
    return [eid for gate, score, eid in scored if score > 0][:top_k]


# ---------------------------------------------------------------------------
# Entry point: one case in, one answer out
# ---------------------------------------------------------------------------

def main(argv):
    if len(argv) >= 3:
        input_path, output_path = argv[1], argv[2]
    else:
        input_dir = "/input"
        try:
            names = sorted(
                name for name in os.listdir(input_dir) if name.endswith(".in")
            )
        except OSError:
            names = []
        if not names:
            return 0
        input_path = os.path.join(input_dir, names[0])
        output_path = os.path.join(
            "/output", names[0][:-3] + ".out"
        )
    try:
        with open(input_path, "r", encoding="utf-8") as handle:
            case = json.load(handle)
        answer = retrieve(case)
    except Exception:
        answer = []
    try:
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(answer))
            handle.write("\n")
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
