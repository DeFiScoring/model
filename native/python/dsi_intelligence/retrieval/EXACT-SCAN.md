# Bounded exact vector ranking

The scan uses the reference dot product and the same descending score and input-order tie break. It visits vectors in
cooperative blocks and retains only the best fusion depth. The scorer recomputes an exact similarity for a candidate that
reached the fusion through another arm, even if it missed the vector cutoff. Missing entries, stale text digests and
nonpositive scores contribute no vector hit.

An embedding is shared only inside one search, after an eligible pool has a compatible index. The lookup is keyed by the
exact query and full embedder identity. Authority, filters and live rights remain per search. Set the retriever config
`vector_reference` to true for full-list rollback and parity checks.

From `native/python` run `uv run --locked python -m tests.retrieval.bench_exact_vectors`. Optionally pass row sizes on the
command line. At each size the benchmark resets seed 32, builds 384-dimensional unit vectors, then verifies exact top-50
parity and reports 21 timed scans per mode with alternating execution order. It measures scratch allocations in a separate
traced invocation and records the first cooperative block and the delay from cancellation to scan exit. Resident process
RSS includes the generated index. The two-pool regression measures query embedding calls separately.
