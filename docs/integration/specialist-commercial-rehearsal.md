# Installed specialist and commercial review rehearsal

Refs #303, #331, #232, #48 and #110. The installation rehearsal uses public synthetic inputs and a local scripted endpoint. The commercial report reads public Git objects and makes zero authorizations.

## Reproduce the specialist drill

Use a disposable Linux host with the repository's pinned toolchains and cached dependencies. From a clean checkout, set `PREFIX` to an empty installation location. The Git commit passed to the drill must match the installed manifest.

```bash
python3 migration/install.py install --prefix "$PREFIX"
python3 migration/install.py health --prefix "$PREFIX"
unshare --user --map-root-user --net python3 migration/stack/offline.py \
  python3 migration/stack/specialist.py --prefix "$PREFIX" --commit "$(git rev-parse HEAD)" > "$REPORT"
```

The drill checks the manifest, installed binaries, executable types and content hashes before it starts a workflow. It compares bundle and receipt digests against the files actually emitted. The manifest is a consistency check. Independent reviewers still need a trusted build and provenance.

Run the corpus stages separately on a host without user namespaces. Set the temporary directory outside every checkout, including any parent workspace checkout. This runs the actual intake, release, dataset and readiness readers and checks withdrawal again after restoring an older release. It starts no model.

```bash
"$PREFIX/current/libexec/dsi/python/bin/python" migration/stack/specialist_corpus.py \
  --prefix "$PREFIX" --commit "$(git rev-parse HEAD)" > "$CORPUS_REPORT"
```

The corpus stage calls `datasets build`, `datasets summary` and `models status --verify` from the installation. It binds the evaluation to the dataset manifest digest and retains the signed release and summary identities. The empty rehearsal catalogue documents that no model has standing. The report keeps the verified installed build separate from the simulated dataset-use decision. An expired or withdrawn dataset produces no fresh summary. The older data release cannot override the retained revocation watermark.

The single specialist is `liquidity-liquidation`, with synthetic inputs of 100 into a no-fee pool with 1,000 units on each side. The independent expectation is `floor(100 × 1000 / 1100) = 90` pool units. A separate signed note supplies the requirement for a second source. The workflow pins the Rust program and signed release, reads a Go-built index, and uses the installed Python command. Its separate evaluator observes the exact number and the note against fixed public expectations. Each arm uses the same question. The retrieval arm has no calculation interface, the deterministic arm has no model, and the combined arm has both. The sibling case withholds the note from the specialist's known sources. The judge reads fixed expectations from its own script and accepts observations through a separate process. This tests the evaluation wiring with a known local endpoint. The fixture shares the operating-system user with the judge.

The drill exercises:

- A denied calculation when the synthetic session is absent, before any prompt reaches the endpoint.
- A re-run from the sealed bundle and a cancelled run after the local endpoint sees the request.
- Withdrawal from the same signed channel, refusal to replay the original bundle unchanged, and an attempted restore of the old release with the newer watermark kept.
- A read-only recovery check of a copied home with an enabled inference switch. The copy gets no permission to resume.
- An expired evaluation using the existing invented readiness fixtures in historical replay mode. The actual run uses its installed registry snapshot and stays blocked at model registration.

For the four-language identity check, use the existing wire peers with the report from that same run:

```bash
cargo build --locked --release --manifest-path native/rust/Cargo.toml --example peer
go build -C migration/contracts/clients/go -o "$GO_PEER" .
python3 migration/stack/specialist_identity.py --report "$REPORT" \
  --rust native/rust/target/release/examples/peer --go "$GO_PEER"
```

The four clients compare canonical bytes and digest for the same manifest, program hashes, profile version, synthetic endpoint identity, workflow bundle, corpus and evaluator result. The Rust receipt and evaluation request must name the installed calculator digest. Keep the report and any scratch state outside the checkout. The drill deletes its disposable home on exit. Each stage records available observations and uses null for unmeasured resource facts. Scripted token counts do not measure a real model. One run per arm cannot establish a p95. The installed-stack check runs the same drill and identity comparison through the existing offline runner.

The workflow report keeps the product qualification state separate from the independent synthetic observation. A technical pass supplies no model grant, sealed private holdout, human decision, licence or launch permission. For a real trial the operator still needs a reviewed and admitted artifact, permitted research snapshot, current authority, sealed fresh evaluation, named hardware and an independent reviewer. Restoring the release alone tests the retained watermark. A whole-host restore and live lease continuity still belong to #232.

## Commercial evidence

```bash
python3 migration/stack/commercial.py --website "$WEBSITE_GIT" \
  --product-revision 92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8 \
  --model-revision 1d7a4b12f8fe32fd9fbdee9d06f9f974eedc862d \
  --audience professional --region synthetic --at 2026-12-29T00:00:00Z
```

This revision has **15 pending launch decisions and zero inferred authorizations**. The launch matrix reconciliation records revision `1baa42c4d8f99f5e6e9dd24428405e3b369dd827`, different from the reviewed snapshot. The older verification gates are marked superseded. The 19 proposed Pro decisions remain a separate register. [Launch register](https://github.com/DeFiScoring/website/blob/92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8/docs/decisions/launch-matrix.json) · [Pro proposals](https://github.com/DeFiScoring/website/blob/92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8/docs/decisions/pro-commercial-packet-2026-12-25.md)

`--evidence FILE` takes up to 10,000 normalized records. Each names one capability and gate, product and model revisions, audience and region, test outcome, provenance, producer and reviewer, validity interval, withdrawal flag, and an opaque reference. Only stable labels and counts enter the report. Draft, synthetic, skipped, conflicting, stale, withdrawn, mismatched and self-reviewed records remain blocked. A typed reported pass can reach human review. Reviewers independently verify the attested source, sign-off and deployment state. A reported pass supplies no product permission.

The 10,000-record synthetic test reproduced the same digest in both input orders. Five local repetitions took
a median 315.14 ms. A separate traced run allocated 14,091 peak bytes above the prebuilt input list and
produced 4,542 bytes of JSON. There is no earlier benchmark with the same checks.

| Area | Remaining verification |
|---|---|
| Deterministic core, personal reports and professional delivery | Product owner checks live delivery controls, approved audience, review and rollback. Technical evidence for one route stays within that route. |
| Research and news | Rights reviewer checks metadata, summary, full-text analysis, quotation and redistribution individually. Intake or indexing rights confer no other right. |
| Model routes | Each route needs its own approved artifact, licence, model and scope qualification. Runtime evidence for another route stays with that route. |
| Payment and scheduling | Commercial owner verifies the tariff and settlements. Operator verifies consent, scheduling controls and stop conditions. |
| ChatGPT, Claude, local MCP and offline files | Connector owner verifies each channel contract, audience and rights separately. The deployed state stays unverified. |

At model base `1d7a4b12f8fe32fd9fbdee9d06f9f974eedc862d`, the pending interface changes below are inputs for integration review. Their open heads were inspected as references. They were not merged into the rehearsal or counted as reviewed evidence.

| Lane | Review reference |
|---|---|
| Local model authority and scoped runtime | [#338](https://github.com/DeFiScoring/model/pull/338), [#347](https://github.com/DeFiScoring/model/pull/347) |
| Corpus rights and protocol provenance | [#346](https://github.com/DeFiScoring/model/pull/346), [#363](https://github.com/DeFiScoring/model/pull/363) |
| Financial receipt fields, clause checks and inference observations | [#354](https://github.com/DeFiScoring/model/pull/354), [#355](https://github.com/DeFiScoring/model/pull/355), [#358](https://github.com/DeFiScoring/model/pull/358) |
| Evaluation lineage, acceptance and readiness | [#339](https://github.com/DeFiScoring/model/pull/339), [#340](https://github.com/DeFiScoring/model/pull/340), [#341](https://github.com/DeFiScoring/model/pull/341) |
| Commercial quality and usage evidence | [#360](https://github.com/DeFiScoring/model/pull/360) |

For a second-person review, freeze the website and model revisions and repeat the two reports. Compare the commercial digest and capability rows at the same clock, verify run identities and test results, then send unmatched scope, rights and evidence to the accountable owners. Keep Pro proposals, product launch decisions and model qualification separate. No state in these reports authorizes activation.

Rollback removes the disposable installation and restores any copied test directory from its separately kept fixture. Retain the newest external withdrawal watermark. The commercial command changes no product setting or live state.
