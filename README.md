# Memory Systems Challenge — memeval retrieval

A memory retrieval system for the make.fun bounty
**"Memory Systems Challenge: Beat the Baselines on memeval"**.

`main.py` (Python 3.13, standard library only, no network) reads one case
from `/input/<id>.in` — `{"events": [...], "request": {...}}` — and writes
a ranked list of at most `top_k` (10) evidence event ids, or `[]` when
nothing supports the query, to `/output/<id>.out`.

## How it works

1. **Eligibility filter (the gold rule).** An event can be evidence only
   when it is the asking user's own, not superseded/archived, not
   resolved, not an open question, not pinned, its scope is not
   `user:universal`, and its scope shares a domain with the query's
   scope (an event with no scope is in every scope). Everything else
   is excluded before ranking, so pinned facts, open questions,
   universal preferences, superseded beliefs, out-of-scope beliefs and
   other users' beliefs can never be returned.

2. **Lexical ranking.** BM25-style TF-IDF over stemmed terms from the
   event content, with terms from `canonical_name` / `aliases`
   repeated 3x, so a belief that is *about* a queried entity outranks
   one that merely mentions it. A superseded belief's wording is
   inherited (at content weight) by the active successor at the end of
   its supersession chain, so a query phrased with an old tool's name
   still finds the successor. Query terms also match by prefix
   (`mongod` → `mongodb`) and by Damerau distance 1 for long terms
   (`typsecript` → `typescript`, `mongoose` → `moongoose`), both
   discounted, so typos and truncations still retrieve. Prefix
   matching uses the raw (unstemmed) forms with the shorter side at
   least 5 characters, and edit-distance matching needs terms of at
   least 7 characters, so short near-misses such as `mango` for
   `mongo` or `k9s` for `k8s` do not match. Recency is not scored:
   a newer belief is not better evidence.

3. **Answer gate.** A non-empty answer is returned only when some
   eligible event is a plausible citation: a query term matches the
   event's canonical name, or a whole multi-word alias is covered by
   the query, or at least two distinct query terms match the event's
   content, or (for "where does the user live?" style queries, without
   a modal verb) the event states a move/residence ("moved to
   <Place>"). Otherwise the answer is `[]` — the no-evidence cases are
   worth 27 of the 100 points, and a wrong non-empty answer fails
   them. A blank query always yields `[]`.

   Events that pass the gate rank ahead of other events, then by BM25
   score, then by id, so the output is fully deterministic: the same
   input always produces the same bytes.

Nothing is hardcoded to any case, event id, or gold set.

## Local evaluation (public dev examples, kit scorer)

| metric | result |
|---|---|
| hit@10 on evidence cases | 44 / 44 |
| empty-result correct on no-evidence cases | 31 / 33 |
| cases passed (kit scorer) | 75 / 77 |
| dev score (manifest points) | 98 / 100 |

The two misses (`dev-055`, `dev-069`) are design-boundary cases where
the gold set is empty despite a strong lexical match (e.g. a query
about error handling "in my repository layer" matching the general
error-handling belief). For comparison, a plain BM25 over the same
eligibility filter scores 67 / 77 on the same dev set (40 / 44
evidence, 27 / 33 empty).

Runtime per case (3 runs over all 77 dev cases, this machine):
mean 0.057 s, p95 0.113 s, worst 0.218 s — well under the 0.9 s cap.
Two full runs over the 77 cases produced byte-identical outputs.

## Run it

```sh
python3 main.py            # reads /input/<id>.in, writes /output/<id>.out
python3 main.py in.json out.json   # explicit paths (local testing)
```
