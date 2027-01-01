# Corpus readiness evidence

`datasets summary INPUT.json --simulated` exercises the producer against a signed synthetic release. Use the private same-host dataset files
from `datasets build`. The inputs are `manifest` (path), `facts`, `exclusion`, `knowledge`, `decision`, `built_by` and `purpose`.
The knowledge, facts and evaluator exclusion inputs follow the build command. Use the exact manifest purpose.

The producer emits `dsi.corpus-summary.v2`. The `digest` is the dataset manifest digest used for the evaluator's corpus identity.
`evidence_digest` covers the envelope except itself. The producer name, exact purpose, grant purpose, audience, cutoff, current release
and notice, exclusion digest, and datasets kept separate are recorded alongside aggregate counts. Source provenance commits to the source
identity, content revision, and current grant through one digest. Opposing passages with the same claim are counted without emitting the
claim. The expiry is the earliest of release, notice, grants, reviews and the dataset-use decision. An incomplete, changed, expired or
withdrawn input does not emit a summary.

Calling `summarize` with a signed research decision requires an operator-configured `DatasetDecisions` instance. It binds the dataset,
builder, purpose, audience, cutoff, release, notice and expiry to the request. The summary checks the release, notice and durable
authority standing again before returning aggregate evidence. Test permits and summaries are always synthetic; the version 1
callback is fixture-only. The CLI has no live authority configured and requires explicit simulation. The optional
`--legacy-diagnostic` projection supports historical readers and always marks the input synthetic. The installed readiness reader
accepts v2 directly, preserves the redacted provenance and keeps saved evidence diagnostic until current trusted source state can
be checked. The envelope digest detects changes to the evidence.

Use `PYTHONPATH=tests uv run --locked python -m tests.datasets.bench_summary` from `native/python` to reproduce the 1,000 and 10,000 row
projection benchmark. It exercises the verified-view interface using invented passages. Add `--signed` for the 1,000-row
signed-store benchmark. A single release generation is limited to 5,000 objects, so the 10,000-row benchmark measures projection
through the view interface. The wall time begins after the fixture and manifest are built, and peak RSS includes setup. The command
round trip is covered by `test_summary.py`.

Activation requires a licensed export, authenticated source admissions, a current evaluator exclusion generation, and a human-authorized
dataset-use provider. This producer currently accepts admitted passages from a signed release. Observed rows require a verified source
connector before they can supply corpus readiness evidence.
