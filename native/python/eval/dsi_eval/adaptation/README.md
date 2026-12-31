# May a model be adapted, and can it be taken back?

For [#221](https://github.com/DeFiScoring/model/issues/221). It prepares decisions for a person. **It cannot train, sign, register or approve anything**, and `training_authorized` is false in every result.

| File | Does |
|---|---|
| `decision.py` | One table for all options against one fixed control. The simplest option that works ends the question |
| `supervision.py` | A recurring development failure and currently reviewed engineering memory give one bounded proposal |
| `config.py`, `experiments.v1.json` | The configuration of a classifier, LoRA or QLoRA experiment, its checks and its size. The three drafts are blocked: no base, data, budget or speed has been chosen |
| `promotion.py` | The package that a person may sign for the registry (#210), and a rehearsal of the rollback on a copy |
| `lineage.py` | The frozen comparison and its join to an independently issued portfolio receipt |
| `state.py` | A copied registry state on files: signed steps, withdrawal, expiry, scope, replay, restart |

The rules for rights, options and proposals stay in `dsi_eval/learning/`. The receipts come from `dsi_eval/portfolio/` (#220).

```bash
python3 -m dsi_eval.adaptation table
```

```bash
python3 -m dsi_eval.adaptation drafts
```

```bash
python3 -m dsi_eval.adaptation rehearse
```

All three use invented input and write only into a temporary folder.

## Verdicts

- `stop`: measured without a useful gain, or a guarded case was lost.
- `defer`: something is missing, for another corpus or control, out of date, or invented.
- `go` for an option that keeps the weights: the simplest one that works.
- `go` for changed weights: every simpler option was measured and failed, and the proposal is complete. A person may then be asked for the budget and for one experiment. Both are still open.

## Prepare a supervised improvement

Start with evaluator-owned development studies that observed the same control and corpus in distinct periods. `supervision.propose` uses known failures per independent family. It requires the existing recurrence floor in every contributing period and the longer persistence rule for a change that would affect weights. The exact study documents need independent verification before reported observations can support a proposal. Synthetic tests yield a rehearsal.

Provide scoped engineering memory from `MemoryAccess.advice` as of the proposal time, along with its `check_plan` port. Advice entries need only the ID, decision digest and receipt digests. The proposal keeps their references and revocation sequence. The port rechecks standing when rebuilding a proposal. A withdrawn or unauthenticated lesson blocks the proposal. Case text, memory bodies and heldout observations stay outside this handoff. The output names the comparison, control, candidate and corpus for review before the evaluation opens.

The synthetic table covers prompt, deterministic tool and retrieval comparisons. The configuration preflight compares a smaller classifier with adapter drafts using the same evidence requirements. Each weight-changing option requires separate approval before an experiment. Configuration estimates can rule out a budget and remain subject to measured resource evidence and owner review.

## Freeze and reopen a review packet

1. Use `decision.freeze_comparison` before evaluation. Record the exact control and candidate digests, the registry profile digest, the corpus generation, the task and scope, the context ceiling, the evaluation plan and window, the intended option, and the rehearsal and rollback profile digests. For an evaluated candidate, use the canonical digest of the evaluator's artifact `parts` as `configuration`. The pinned runtime, prompt, tools or policy must cover any feature and retrieval configuration that affects the result.
2. Store the frozen comparison and the full digest of the issued aggregate receipt in `decision.measurement` before selecting an option. Pass those measurement documents to `decide`. Context, control, corpus and validity constrain the comparison.
3. Use `promotion.rehearse` with that comparison and the exact statement. Use a version 2 qualification statement with the exact registry profile, mapped specialist and measured artifact parts. The simulator translates it to its historical format and frozen rehearsal profile within its copy. The copied state exercises promotion, withdrawal of the frozen corpus parent, rollback, and two restarts. Its witnessed state digest must match after each restart. The signed steps use test-only approvals.
4. Reopen with `promotion.package` using the original measurements, receipts and rehearsal. The selected receipt ties the paired gain to the frozen plan. Include any additional receipts required by the registry for the specialist task. The evaluator-controlled `verify_evidence` authenticates the measurements, decision and exact receipt set, including receipt proof. The receipt must contain one pair for the selected control with the same effect and interval. A separate `verify_rehearsal` port checks the exact replay record. Supply a `verify_registry` port that returns the unsigned request produced by `dsi-intelligence models request qualification` using the pinned catalogue, minimum catalogue version, review time and authority request context. Adaptation checks the returned request against the exact statement and authors and records its digest. The caller runs the separate registry process. Missing verification or registry eligibility keeps the packet blocked. A ready packet still requires a separate signed human decision and explicit application through the registry.

For a classifier preflight, pin the complete feature specification by digest. A frozen training configuration binds the classifier settings and feature specification together as the digest of `{"config": config, "features": feature_configuration}`. Other weight-changing proposals use the exact configuration digest. A complete preflight remains a request for human review and carries no training or promotion authority.

Version 1 decisions and receipts and older rehearsals remain readable as history. Version 2 review packets require a version 2 portfolio receipt and version 3 rehearsal evidence. Disable issuance of new packets to roll back and retain historical files for audit.

## Rules of the state

- Nothing is qualified until a person has signed a statement for exactly this profile, task, scope, context and period.
- Every read checks the original decision, current signer independence and expiry. Revoking a rollback decision ends that activation. A separate approval is needed to restore a version.
- A signature works once. A rollback request names the state that it is about, so it cannot be used later.
- A rollback reaches only a version whose own statement is still valid. If there is none, nothing is qualified.
- Withdrawing data, a file, an evaluation receipt or a profile needs no signature. It ends every candidate made from it, also after a restart.
- Keep the last witnessed event count and head digest outside the copied state. `load(at_least=N, known_head=HEAD)` refuses shorter histories and rewritten histories at that offset.

## Known gaps

- Historical `dsi.model-qualification.v1` documents still work in the simulator for replay. Only a registry-checked version 2 statement may be prepared for signature.
- Production qualification needs the corresponding authority operation and a compatible registry reader. All signatures in these tests come from a stand-in.
- A caller-supplied witness anchors the chain to the last observed state. The rehearsal is limited to disposable copied state.
- The memory estimate counts weights and trained numbers only. It can rule a machine out, and never in.


## Reproduce the review

```bash
cd native/python/eval
uv run --locked python -m unittest discover -s tests/adaptation -t .
uv run --locked python -m tests.adaptation.bench_rehearsal
```

The benchmark uses two fixed loads on invented fixtures. The original state remains byte-for-byte identical. The existing model-registry boundary test consumes a serialized synthetic statement in a separate process. The signed authority inventory remains the source of truth for registry operations.
