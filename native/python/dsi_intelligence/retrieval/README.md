# Retrieval (#12)

Finds released documents and code for a question, or abstains.

```
filters -> ranking arms -> fusion per pool -> optional reranker -> merge -> support check -> recheck -> pack
```

- `retriever.py`: `search()` and `resolve()`
- `rank.py`: exact, lexical (BM25) and hashed n-gram arms, and rank fusion
- `question.py`: parts, names and the kind of answer that a question needs
- `vectors.py`: vector index for a learned embedder from `dsi_intelligence/inference`
- `code_pool.py`: cuts the files of a code index (#9) into passages with byte-exact citations
- `pack.py`: bounded quoted context with native citations
- `filters.py`: metadata, time, path and entity filters
- `contradictions.py`: hints for passages that differ in a number or a negation
- `interface.py`: the stable interface `dsi.retrieval.v1` and a check for results
- `numbers.py`, `text.py`: arithmetic and text rules that keep every score equal to the JavaScript reference
- `bench/`: scoring code. Its synthetic questions are test data in `tests/retrieval/fixtures/`

Retrieval has no store. Indexes and the result cache live in memory and are built again from the release and the code pool.

## Commands

| Command | Purpose |
|---|---|
| `dsi-intelligence retrieval bench [--rows] [--models FILE]` | 51 development questions, one entry for each arm |
| `dsi-intelligence retrieval scenarios [--rows]` | 30 questions on protocols, contradictions, time and history |
| `dsi-intelligence retrieval independent [--rows]` | 90 questions by an author who had not seen the retriever |
| `dsi-intelligence retrieval calibrate [--rows]` | Whether any threshold is good enough on questions about a world that it was not chosen on. It never allows one |
| `dsi-intelligence retrieval support [--rows]` | How well it knows that nothing answers a question: 180 questions, half without an answer |
| `dsi-intelligence retrieval scale [--passages N]` | Index time, query time and memory at N and 2N synthetic passages |

Add `--metrics` to `bench`, `scenarios` or `independent` for Recall@K, MRR@K, binary nDCG@K, verified packed citation recall and abstention precision and recall. Supplemental disagreements stay out of primary ranks. Citation recall counts only exact cited passages that fit the budget and resolve against the current source. Add `--independent-support` to measure the support policy used by the current assistant.

From `native/python`, run `python -m dsi_intelligence retrieval independent --metrics --independent-support --rows` on the exposed query set. Run `PYTHONPATH=tests:. python -m tests.assistant.bench_search --scale 1` and repeat with `--scale 2` for the equal-budget stand-in comparison. The stand-ins exercise ranking, citation verification and resource accounting. A qualification run requires admitted releases, authorized installed artifacts and a fresh question set from the independent evaluator.

All but `scale` need a checkout. An installed package has no questions. It reads them from the checkout around the working directory, and without one it refuses with `bench_cases_missing`. Nothing outside `command.py` imports `bench/`, and a search never opens a file of it.

## Rules

- Rights, evaluation exclusions, revision, release, validity date and review date are checked before ranking. They are checked again after a cache read and before the result is returned.
- Without an exclusion list, nothing is eligible.
- Code and documents are ranked separately. A result is capped for each source and each pool.
- When a passage belongs to a disputed claim, the other side is returned too. They are packed together or not at all.
- At most `max_opposing` passages are added for each missing side. If the other side exists but this reader may not see it, or its review has expired, the passage has `other_side: "not_available"`.
- Naming a function does not support an answer by itself. The rest of the question needs support too, in the same passage or in one that uses every part of the name side by side. Both halves have to be current and in the result, and the pack drops the support when one half does not fit.
- A passage supports an answer only when it uses every name in that part of the question. Names are capitals inside a sentence, versions such as "V3" and numbered things such as "audit 2".
- It also has to have the form of the answer: a number for "how many", a date for "when", an actor for "who", and the same ordinal for "the second audit". These rules can only cause an abstention.
- "What does X charge, and who can change it?" is searched as two questions. `parts` then lists each one as `supported`, `insufficient_evidence`, or `not_shown` when `k` was too small for its passage. A passage that supports one part does not support the other. A part without a name takes the names of the part next to it.
- With `demands: true` a passage must also state what was asked for: a cause, an amount, a duration, a name, the property or the right month. `gaps` then says what no passage stated. **It is off by default, because it missed its gate** ([ABSTENTION.md](ABSTENTION.md)).
- With `min_rerank`, support requires a qualifying score. With `independent_support` or `demands` enabled, the passage must also pass the subject, answer-form and exact-literal checks.
- The assistant enables `independent_support`. A supplemental disagreement may be shown for context and must pass its own support checks to answer a question part.
- With native Go indexes the assistant cuts Markdown at headings outside fenced blocks. Citations retain the exact Git line and byte ranges, and revised boundaries carry forward evaluation exclusions from the original indexed spans.
- A passage that this reader may not see counts only from its own `valid_from` date.
- Text whose correction was revoked stays superseded.
- A document passage carries the `access_class` of its record, or `null` when the record has none. A code passage has no such field. The consumer decides what a class permits, and must treat `null` as restricted.
- A rejected or superseded finding is returned as history. It cannot support an answer by itself.
- Vectors need the separate `embedding` right. `build_vectors()` accepts only a view for that use. They are bound to one model, dimension, text form and release. If any of them differs, the arm is skipped and the result lists it in `degraded`.
- `status: "refused"` means that the caller must abstain.

## Interface

`await search(query=, as_of=, revision=, release=, k=, filters=, signal=)` and `resolve(source, as_of=)`. `signal` is a `CancelToken`. Within `dsi.retrieval.v1` fields are only added. `result_problems(result)` lists what breaks the interface.

- `filters`: `pool`, `topics`, `states`, `confidence`, `access_classes`, `source_ids`, `revisions`, `paths`, `valid_from_after`, `valid_from_before`, `entities` and `all_entities`. `entities` accepts records linked to any listed entity. `all_entities` requires every listed entity, such as a protocol, chain and deployment together. If the graph changes during a search, the result is refused. An unknown or malformed filter is refused. A passage without the field does not match.
- A filter cannot hide a dispute: when it removes the other side, the passage says `other_side: "not_available"`.
- `copies`: other places with the same text. They count as one passage. Texts that belong to a claim, or that differ in a warning, confidence or access class, are never merged.
- `evidence.origins`: groups of sources without a common recorded ancestor. It is an upper limit for independent support.
- `possible_conflicts`: pairs of passages whose wording suggests a contradiction. It is a hint and covers the returned passages only, so a filter or a small `k` can leave the other passage out. An empty list proves nothing.
- `entities`: entities of the protocol graph (#19) that the question names. An entity that only unavailable records mention is not named. `ambiguous` lists names that several entities share.

## Comparison

The tables were measured with the JavaScript reference. The compatibility profile of the Python port gives the same rows for every question, and a parity test compares them. Times and memory are not part of that: they are marked where they come from JavaScript.

51 synthetic questions, k = 5. 17 of them have no answer in the set, and 8 of those are near misses: a passage has the right words but not the answer. The first six columns come from `dsi-intelligence retrieval bench`. The website column is an earlier run of the website's own retriever. It cannot be repeated: the import gate refuses that file (`review_missing`), so the option that ran it was removed. It can come back once a person has reviewed the file.

| | Exact | Lexical | Hashed | Exact + lexical (default) | All three | Website |
|---|---|---|---|---|---|---|
| Expected passages found | 0.19 | 0.87 | 0.87 | 0.87 | 0.87 | 0.88 |
| Found and answered | 0.18 | 0.71 | 0.71 | 0.71 | 0.71 | 0.88 |
| Mean reciprocal rank | 0.21 | 0.83 | 0.85 | 0.83 | 0.83 | 0.81 |
| Unanswerable questions refused | 17/17 | 17/17 | 17/17 | 17/17 | 17/17 | 0/17 |
| Answerable questions refused | 28/34 | 10/34 | 10/34 | 10/34 | 10/34 | 0/34 |
| Invalid citations | 0 | 0 | 0 | 0 | 0 | 0 |

- Hashed n-grams did not find more passages than words did. They stay available but are off by default.
- **9 of the 10 paraphrased questions are refused.** The passage is often found, but nothing proves that it is relevant.
- The website's retriever leaves abstention to its caller, so its 0/17 is by design. It indexes code only, so the documents were given to it as stand-in files.

### Protocol, architecture, contradiction, time and history

`dsi-intelligence retrieval scenarios` runs 30 further synthetic questions, 7 of them without an answer. Every setting gets the same passages, filters, k = 5 and a context of 600 tokens.

| | Lexical | Exact + lexical (default) | + symbol | + entity | All with hashed |
|---|---|---|---|---|---|
| Expected passages found | 1.00 | 1.00 | 1.00 | 0.96 | 1.00 |
| Found and answered | 1.00 | 1.00 | 1.00 | 0.96 | 1.00 |
| Found within the token budget | 1.00 | 1.00 | 1.00 | 0.87 | 0.91 |
| Precision | 0.36 | 0.36 | 0.36 | 0.36 | 0.25 |
| Mean reciprocal rank | 0.96 | 0.98 | 0.98 | 0.87 | 0.91 |
| Right choice between answer and abstention | 1.00 | 1.00 | 1.00 | 0.97 | 1.00 |
| Conflicts marked | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 |
| Invalid citations | 0 | 0 | 0 | 0 | 0 |

- **The entity arm made ranking worse, so it stays off.** It lifts everything that the graph links to a named protocol. Entities are useful as a filter. The symbol arm changed nothing here and is off too.
- Precision is low because k = 5 also returns weaker passages, marked `supported: false`.
- `s19` and `s28` used to fail. In `s19`, "did" and "about" counted as rare subject words. In `s28`, a passage without any actor answered a "who" question. The rules in `question.py` came from these two, so 1.00 here is no measure of quality. The next section is.

### Independent questions

`dsi-intelligence retrieval independent` runs 90 questions on 60 invented documents and 12 pieces of code. Their author had not seen the retriever. The rules and thresholds were chosen on one half. The other half was opened once, after the code was committed, and "before" is the code without `question.py`.

| Exact + lexical | Chosen on, before | Chosen on, after | Unseen, before | Unseen, after |
|---|---|---|---|---|
| Expected passages found | 0.93 | 0.96 | 1.00 | 1.00 |
| Found and answered | 0.59 | 0.75 | **0.50** | **0.71** |
| Found within the token budget | 0.54 | 0.71 | 0.47 | 0.68 |
| Precision | 0.26 | 0.27 | 0.26 | 0.28 |
| Mean reciprocal rank | 0.88 | 0.86 | 0.86 | 0.85 |
| Unanswerable questions refused | 6/11 | 9/11 | **7/11** | **7/11** |
| Answerable questions refused | 14/34 | 7/34 | 17/34 | 10/34 |
| Conflicts marked | 2/4 | 2/4 | 1/4 | 1/4 |
| Query p95 (JavaScript) | 2.1 ms | 2.6 ms | 2.4 ms | 3.0 ms |

- **On unseen questions it answers more, and it does not refuse better.** 4 of 11 questions without an answer still get one. The gain in refusals on the first half did not carry over.
- No arm did better. Exact matching adds nothing to words on the unseen half. The hashed arm changes no answer there and costs twice the time. It is the only local hybrid that was run, because no learned model was available for this run.
- Conflicts are marked only between passages that carry the same claim ID. The others are missed.
- After the unseen half was opened, one rule was extended ("which exchange" needs the word "exchange"), because the older set above requires every refusal. A code review then found that compound questions could borrow evidence from another part, and that was fixed. No number of this table changed, apart from the times.
- **Both halves are spent.** Two newer sets are in [ABSTENTION.md](ABSTENTION.md). There, 30 of 45 unseen questions without an answer got one.

### Time and memory

`dsi-intelligence retrieval scale` also gives `found_at_5`, the share of 100 passages that a search for four of their own words finds: 0.97 at 2,000 passages and 0.96 at 4,000. 1% of the documents changed. One machine that also did other work, one run for each row.

| | Passages | Index from nothing | After the change | Index memory | Query p50 / p95 | Peak of the process |
|---|---|---|---|---|---|---|
| Python | 2,000 | 166 ms | 28 ms | 13 MiB | 40 / 115 ms | 89 MiB |
| JavaScript | 2,000 | 74 ms | 16 ms | 12 MiB | 32 / 39 ms | 209 MiB |
| Python | 4,000 | 340 ms | 58 ms | 25 MiB | 79 / 158 ms | 142 MiB |
| JavaScript | 4,000 | 164 ms | 41 ms | 23 MiB | 59 / 83 ms | 387 MiB |

Index memory is counted by `tracemalloc` in Python and by the heap size in JavaScript, so the two columns are not the same measure.

Only the analysis of unchanged text is reused. The statistics are computed again, so a passage that left the pool leaves no trace. Vectors are reused for the same model, text and right only.

### Learned models

These numbers come from the JavaScript reference. No model has run with the Python port.

Qwen3-Embedding-0.6B and Qwen3-Reranker-0.6B ran locally on a CPU with llama.cpp build 13680. Every threshold below was chosen on the same questions, except in the two-fold rows. There it was chosen on one half and measured on the other.

| Setting | Found | Found and answered | Unanswerable refused | Answerable refused |
|---|---|---|---|---|
| Default, no model | 0.87 | 0.68 | 17/17 | 11/34 |
| Embedding, `min_similarity` 0.40 | 0.93 | 0.93 | 6/17 | 1/34 |
| Embedding, `min_similarity` 0.65 | 0.91 | 0.69 | 16/17 | 10/34 |
| Embedding, two-fold | | 0.81 | 10/17 | 5/34 |
| Reranker, `min_rerank` 0.90 | 0.87 | 0.81 | 13/17 | 6/34 |
| Reranker, two-fold | | 0.75 | 13/17 | 8/34 |
| Both, `min_rerank` 0.90 | 0.96 | 0.81 | 13/17 | 6/34 |
| Both, two-fold | | 0.75 | 13/17 | 8/34 |
| Both for the order only, support by words | 0.96 | 0.66 | 17/17 | 11/34 |

**Decision: both stay off by default.** They find more passages and answer paraphrases, but no threshold refused all unanswerable questions. Near misses are the reason. Used only for the order, they put the right passage higher (mean reciprocal rank 0.95 against 0.83) and answered no further question. The reranker took 25 to 40 seconds for one question and 42 passages.

To repeat the run, start two local servers and pass `--models FILE.json`:

```json
{"embedder": {"url": "http://127.0.0.1:8091", "name": "qwen3-embedding-0.6b", "version": "q8_0", "digest": "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439", "dim": 1024, "min_similarity": 0.4, "query_prefix": "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"},
 "reranker": {"url": "http://127.0.0.1:8092", "name": "qwen3-reranker-0.6b", "version": "gguf", "digest": "9c9c23f7de6dce710fe77bb698659d06179d42075b13834af260c3f2145af662", "min_rerank": 0.9}}
```

`digest` is the SHA-256 of the GGUF file.

## Token budget

`estimate_tokens()` is meant to be too high. The JavaScript original, which counts the same, was measured: compared with the Qwen3 tokenizer on the first 4,000 bytes of 538 website files, it was 1.1 to 2.2 times the real count and never below it. The earlier rule of three bytes for each token was too low for 88 of 150 JSON files. Pass `count_tokens` when the limit is hard.

## Rollback example

Retrieval stores nothing. To go back to the behaviour before the question rules, switch them off:

```python
create_retriever(**pools, config={"parts": False, "names": False, "answer_form": False})
```

Indexes are built again from the release and the code pool, so there is nothing to restore.

## Limitations

- The models ran on one machine and on synthetic questions only. The quantisation of the reranker file was not checked. The thresholds were swept with cached reranker scores.
- The word endings were chosen on the 51 questions, and the support threshold on them and on one half of the independent set. The near misses were written after a review found that failure. The scores are therefore optimistic, and they say nothing about real research.
- The parts of a name can meet by chance at the end of one sentence and the start of the next. "Audited the token supply. Rate limits ..." still counts as an explanation of `supplyRate`.
- The set is public and small. It can never serve as a holdout.
- The JavaScript code pool was tried by hand on the website at its pinned commit, with the unmerged index from #9: 6,013 files became 38,962 passages, and all of about 40 sampled citations resolved to the same bytes. The first query took 4.8 s and later ones up to 0.2 s. Answer quality on real code has not been measured, and the committed tests use synthetic files.
- The Python code pool gave the same 7,308 passages and the same 50 results as the JavaScript one on one checkout of the reference. Its quality on real code has not been measured either.
- Python 3.13 knows Unicode 15.1 and Node 22 knows Unicode 17. Text in a script that is newer than 15.1 can be split into other words. Text that uses older characters is split in the same way.
- Local model ports have run against a stand-in server only.
