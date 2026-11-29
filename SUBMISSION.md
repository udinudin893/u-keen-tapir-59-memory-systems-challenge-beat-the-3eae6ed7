# Submission notes — Memory Systems Challenge (memeval)

Competition: `u-keen-tapir-59-memory-systems-challenge-beat-the-3eae6ed7`
("Memory Systems Challenge: Beat the Baselines on memeval")
Deadline: 2026-12-03T12:00:00Z (19:00 WIB 3 Dec 2026)

## Entry

- Repository: https://github.com/udinudin893/u-keen-tapir-59-memory-systems-challenge-beat-the-3eae6ed7
- Branch: `main`
- Code commit: `40de1bab9985f0b20e4558846731dfa4ba4b37fc` (main.py, README, LICENSE, owner.json; this file was added in a later docs-only commit, code unchanged)
- Entrypoint: `main.py` (Python 3.13, standard library only, no network)
- Licence: MIT. Claim file `.makefun/owner.json` names wallet
  `3D189efmGgTWxjh8QSpDaLuDsLjSBNMKopTteFyvcPyd`.
- Repo created 2026-11-29T18:37:01Z, after the competition opened
  (2026-11-29T01:21:42Z). GitHub About: website https://make.fun,
  topic `makefun`.

**Not submitted yet, and the $0.10 entry fee not paid** — the parent
agent bundles transcripts and submits.

## Design summary

1. **Eligibility filter (the brief's gold rule).** An event can be
   evidence only when it is the asking user's own, not
   superseded/archived, not resolved, not an open question, not
   pinned, its scope is not `user:universal`, and its scope shares a
   domain with the query's scope (an event with no scope is in every
   scope). Verified on the dev set: every gold id is eligible under
   this filter in all 77 cases.
2. **Lexical ranking.** BM25-style TF-IDF over stemmed terms from
   event content, with `canonical_name` / `aliases` terms repeated 3x.
   A superseded belief's wording is inherited by the active successor
   at the end of its supersession chain. Query terms match by prefix
   (`mongod` → `mongodb`) and by Damerau distance 1 for long terms
   (`typsecript` → `typescript`, `mongoose` → `moongoose`), both
   discounted; prefix matching uses raw forms with the shorter side
   ≥ 5 chars, edit-distance matching needs terms ≥ 7 chars, so
   `mango`/`mongo` and `k9s`/`k8s` do not match. Recency is not scored.
3. **Answer gate.** A non-empty answer is returned only when some
   eligible event is a plausible citation: a query term matches the
   event's canonical name, or a whole multi-word alias is covered by
   the query, or at least two distinct query terms match the event's
   content, or (for "where does the user live?" style queries, with
   no modal verb) the event states a move/residence ("moved to
   <Place>"). Otherwise the answer is `[]`. A blank query always
   yields `[]`.
4. Gate-passing events rank first, then BM25 score, then id — fully
   deterministic. Two full runs over the 77 dev cases produced
   byte-identical outputs.

Nothing is hardcoded to any case, event id, or gold set. This is not
a copy of any memeval built-in baseline: the ranking, stemming, fuzzy
matching, supersession inheritance, residence pattern and answer gate
were written from the brief for this entry.

## Dev evaluation (kit's own scorer)

Run against all 77 public dev examples with the kit's scorer
(`program/scorer/main.ts`, checker mode), outputs in `/tmp/memeval/out1`:

| metric | result |
|---|---|
| hit@10 on evidence cases | **44 / 44** |
| empty-result correct on no-evidence cases | **31 / 33** |
| cases passed | **75 / 77** |
| dev score (manifest points) | **98 / 100** |
| hidden-equivalent estimate (73·hit + 27·empty) | **≈ 98.4 / 100** |

For comparison, a plain BM25 over the same eligibility filter
(my own quick implementation, reference only, never shipped) scores
67 / 77 on the same dev set (40 / 44 evidence, 27 / 33 empty;
hidden-equivalent ≈ 88.5). The shipped entry beats it by ~10 points
on the dev-equivalent scale. The memeval baselines on the hidden
suite are null 27, recent 25, bm25 65 — the dev margin over BM25
suggests a clear improvement, though hidden cases are new episodes
and dev rates do not transfer 1:1.

The two dev misses are design-boundary cases where the gold set is
empty despite a strong lexical match, and no lexical rule separates
them from evidence cases without losing real hits:

- `dev-055` "How should I handle errors in my repository layer?" —
  matches the general error-handling belief; gold is empty because
  no belief covers the repository layer.
- `dev-069` "MongoDB collection typing patterns" — matches the
  MongoDB raw-driver belief (mongodb + Collection types); gold is
  empty.

## Runtime (per case, 0.9 s cap)

3 runs over all 77 dev cases on this machine (Python 3.12;
grader uses 3.13):

- mean 0.057 s, p95 0.113 s, worst 0.218 s per case (fresh process
  each, including interpreter start).
- Clean-environment run (`env -i python3 main.py`) exits 0.
- `main.py` is 15,912 bytes, valid UTF-8, no NUL bytes; the repo
  holds only source text (main.py, README.md, LICENSE,
  .makefun/owner.json, .gitignore). `kit/` and `kit.tar.gz` are
  excluded from the repo.

## Rule-compliance notes

- Stdlib only; no network, no binary files, no minified/packed code.
- Deterministic: all set iteration that affects scores or match
  choice is sorted; final sort key is (gate, −score, id).
- On any input/read error the program still writes `[]` rather than
  crashing without output.
- No case ids, gold ids, or answers are hardcoded.
- The kit's checker/scorer were read as the kit permits; no held-out
  data or other entries were accessed.
