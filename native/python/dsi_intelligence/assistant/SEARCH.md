# Qualified local search

`dsi-intelligence ask` defaults to exact and lexical retrieval. `--retrieval FILE` opts into a named local embedding profile, reranking profile, or both for a question against a pinned research release. The released document pool goes straight to the retriever. The existing code shortlist can still serve exact and lexical ranking because the learned arms operate on documents only. The existing evidence and packing contracts receive ranked passages and their dispute groups. A reranker reorders passages. It cannot grant support, change a citation, or bypass the answer checks.

## Operator inputs

The owner-only JSON file uses `dsi.assistant-search.v1`. Its `catalogue`, `places`, `min-version` and `registry_digest` pin a local model registry. `classification` sets the highest content classification allowed for the selected ports. The question's `--classification` must fit that scope. `budget` has positive integer `memory_bytes`, `max_tokens`, `max_wall_ms` and `max_steps`. `embed` and `rerank` each take `model`, `profile` (profile digest), `role` and `authority` (path to that arm's existing Rust worker session file). Use JSON `null` for an unused arm. The embedding arm also takes the private `vectors` file and its approved v2 `generation` digest.

Each arm requires a current signed admission, a qualification for its exact profile and scope, and an existing worker session for purpose `answer`. The registry requires `retrieval_embed` for an embedding arm and `retrieval_rerank` for a reranking arm. Use `assistant.search.search_task` with the exact repository, question, revision, release and `as_of` values, plus the registry and profile digests, arm, classification, budget and, for embedding, vector generation. This creates the task identifier the worker session has to authorize. The existing gateway checks the worker's grant on dispatch. Local GGUF and llama.cpp files must already exist and match the registered artifacts and served identity. The kill switch must be enabled. Both sidecars use temporary Unix sockets, a shared startup deadline and memory allowance, and one retrieval gateway meter for inference time, steps and tokens.

Build the v2 index through `retrieval.vectors.build_vectors` using the pinned passage configuration, the signed release's `embedding` view for the same purpose and audience, and the active exclusion digest. The local adapter checks the supplied generation and the retriever checks it against the current release and rights state. Passage ranking and reranking check purpose-specific grants before use. Revoked passages and citations are removed on the final recheck. Stale rights require an index built from the current view.

When a matching prompt counter is configured, the assistant uses the inference planner to count the serialized messages and schema with the completion reserve before dispatch. It keeps whole cited groups and evidence for the supported parts of a question. It removes duplicate optional prose first and retains the original labels of the passages that fit. Review dispatch uses its own allowance and rechecks the author's evidence.

The `retrieval ` line on stderr carries the registry, question and selected profile digests, index generation when loaded, scope and limits, reserve/dispatch/charged-token totals and reasons for unavailable or degraded arms. Use the dispatch totals to distinguish learned retrieval from an exact/lexical result. Roll back by omitting `--retrieval`. Keep it off by default while issues #213 and #220 require independent evidence.

## Answer verification handoff

The verifier receives the existing evidence contract with the signed release, passage digest, citation offsets, support flags and disagreements. Recheck the cited source and scope on answer release. Treat an insufficient or stale retrieval as an abstention and keep support specific to the cited claim and question part. A rank or reranker score carries no verification authority. The opt-in verifier in [PR #355](https://github.com/DeFiScoring/model/pull/355) consumes that contract.

## Reproduction

Run in `native/python` with the locked Python environment:

```sh
uv run --locked --no-sync pytest -q tests/assistant/test_learned_search.py tests/retrieval
PYTHONPATH=tests uv run --locked --no-sync python -m tests.assistant.bench_search
PYTHONPATH=tests uv run --locked --no-sync python -m tests.assistant.bench_search --scale 2
```

The first command exercises signed synthetic releases and supervised local stand-ins through the assistant entry point. The comparison uses the exposed `dev.v1.json` fixture (SHA-256 `7c38f0a05c06dad8d7add0b293d29174a67809ab9c46d474b353f29d72c0a073`), 51 fixed queries, depth 5 at output, 600 estimated context tokens, up to 8 synthetic calls per query and the same 384 MiB process address-space cap for all arms. The doubled index adds distinct synthetic distractors to both pools and keeps the questions and budgets fixed. The benchmark reports recall, reciprocal rank, citation validity, abstention, context use, search latency and peak memory. It excludes sidecar startup, artifact and index preparation from search latency. The stand-ins measure wiring and synthetic ranking behavior. Separate authorization and independent evaluation are required for any real candidate measurement.
