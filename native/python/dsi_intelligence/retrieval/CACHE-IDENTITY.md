# Retrieval cache identity

Build private indexes with `build_vectors` against the embedding view of the signed release. Pass the same current evaluator
exclusion port used by the search through the `exclusion` argument. Signed views require that port. Indexing applies its
exclusions before reusing a row or sending text to the embedder. Only one batch of new passages is staged at a time.
The v2 index seals its scope, rights and ordered vector rows. Readers
verify that seal before taking an immutable snapshot. Rebuild v1 indexes with the same authorized embedding view.

Passage-space identity comes from the registry's `index_digest` and includes the artifact, runtime, pooling, dimensions,
text form and input limits. Query prefixes and reranker artifacts are bound to results. A registered query-only profile
change can reuse compatible passage vectors and still miss the result cache. Build reuse reselects rows from the current
embedding view and checks the text and rights on each reuse. A signed audience, purpose, notice or exclusion change makes a
prior index ineligible at search time. Learned result keys also bind the current audience, purpose, notice and per-port
passage permissions. Registered ports are checked again even for a warm result. A change to a ranking model, signed
release or notice during learned ranking invalidates the result before it can enter the cache or be served.

Keep the indexes and vector diagnostics in operator storage. Turn off learned arms to fall back to the deterministic search
while an index is being rebuilt.
