# Retrieval (#12)

Finds released documents and code for a question, or abstains.

```
filters -> ranking arms -> fusion per pool -> optional reranker -> merge -> support check -> recheck -> pack
```

- `retriever.mjs`: `search()` and `resolve()`
- `rank.mjs`: exact, lexical (BM25) and hashed n-gram arms, and rank fusion
- `vectors.mjs`: vector index for a learned embedder from `src/inference`
- `code-pool.mjs`: cuts the files of a code index (#9) into passages with byte-exact citations
- `pack.mjs`: bounded quoted context with native citations
- `bench/`: synthetic development set and scoring

## Rules

- Rights, evaluation exclusions, revision, release, validity date and review date are checked before ranking. They are checked again after a cache read and before the result is returned.
- Without an exclusion list, nothing is eligible.
- Code and documents are ranked separately. A result is capped for each source and each pool.
- When a passage belongs to a disputed claim, the other side is returned too. They are packed together or not at all.
- At most `max_opposing` passages are added for each missing side. If the other side exists but this reader may not see it, or its review has expired, the passage has `other_side: "not_available"`.
- Naming a function does not support an answer by itself. The rest of the question needs support too, in the same passage or in one that uses every part of the name. Both halves have to be current and in the result, and the pack drops the support when one half does not fit.
- With `min_rerank`, the reranker alone decides what supports an answer. A passage that it did not score supports nothing.
- A passage that this reader may not see counts only from its own `valid_from` date.
- Text whose correction was revoked stays superseded.
- A rejected or superseded finding is returned as history. It cannot support an answer by itself.
- Vectors need the separate `embedding` right. `buildVectors()` accepts only a view for that use. They are bound to one model, dimension, text form and release. If any of them differs, the arm is skipped and the result lists it in `degraded`.
- `status: "refused"` means that the caller must abstain.

## Comparison

`npm run dsi -- retrieval bench --website DIR` with 43 synthetic questions, k = 5. The website column runs the website's own retriever from a checkout.

| | Exact | Lexical | Hashed | Exact + lexical (default) | All three | Website |
|---|---|---|---|---|---|---|
| Expected passages found | 0.19 | 0.87 | 0.87 | 0.87 | 0.87 | 0.88 |
| Found and answered | 0.19 | 0.65 | 0.65 | 0.68 | 0.68 | 0.88 |
| Mean reciprocal rank | 0.21 | 0.83 | 0.85 | 0.83 | 0.85 | 0.81 |
| Unanswerable questions refused | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 | 0/9 |
| Answerable questions refused | 27/34 | 12/34 | 12/34 | 11/34 | 11/34 | 0/34 |
| Invalid citations | 0 | 0 | 0 | 0 | 0 | 0 |

What this shows:

- Hashed n-grams did not find more passages than words did. They stay available but are off by default.
- **All 10 paraphrased questions are refused.** The passage is often found, but nothing proves that it is relevant. A learned model may close this gap.
- The website's retriever leaves abstention to its caller, so its 0/9 is by design. It indexes code only, so the documents were given to it as stand-in files.

## Token budget

`estimateTokens()` is meant to be too high. Compared with the Qwen3 tokenizer on the first 4,000 bytes of 538 website files, it was 1.1 to 2.2 times the real count and never below it. The earlier rule of three bytes for each token was too low for 88 of 150 JSON files. Pass `count_tokens` when the limit is hard.

## Limitations

- **Qwen3-Embedding-0.6B and a reranker have not been run.** Their code paths are tested with a stand-in that knows four concepts. No benefit is claimed, and neither is on by default.
- The support thresholds and the word endings were chosen on these same questions. The scores are therefore optimistic, and they say nothing about real research.
- The set is public and small. It can never serve as a holdout.
- The code pool was tried by hand on the website at its pinned commit, with the unmerged index from #9: 6,013 files became 38,962 passages, and all of about 40 sampled citations resolved to the same bytes. The first query took 4.8 s and later ones up to 0.2 s. Answer quality on real code has not been measured, and the committed tests use synthetic files.
