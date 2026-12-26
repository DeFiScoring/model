# Assurance applicability (#20)

Answers one question: does dated assurance still cover the code in force? It reads published records only. It never probes a contract and never says that a protocol is safe.

| File | Purpose |
|---|---|
| `records.mjs` | Deployments, changes, claims and incidents, each with revisions |
| `evaluate.mjs` | `evaluate(...)`: state and reasons; `timeline(...)`; `invalidations(...)` for dossier owners |
| `checklist.mjs` | 14 defensive review questions with pinned citations; `gapReport(...)` |

The first state with a reason wins: `not_yet_effective`, `withdrawn`, `invalidated`, `disputed`, `unverified`, `review_required`, `applies`. Every reason is returned. Only `applies` may be shown as verified, with its limitation text.

- Only an executed change alters what is in force. Proposal, queue, execution, cancellation and pause dates are separate.
- A beacon upgrade changes every proxy attached to it.
- A declared assumption that changes invalidates the claim. An undeclared dependency that changes asks for a review.
- A return to reviewed code asks for a review, because storage may have changed in between.
- A change or incident that became known only after the review asks for a review, even if it happened earlier.
- An internal review is never shown as verified.
- `invalidations` lists every new reason against a claim, also when the claim was already blocked.
- **A report covers named contracts.** The deployment must record its `component`, and the report must list it. The same code under another name is a `scope_mismatch`. Without a recorded name the answer is `unverified`.
- **Source revision and compiler are compared when the deployment records them.** A difference is a `scope_mismatch`. What the deployment does not record is listed in `not_compared`, and the answer rests on the code hash alone. It can still be `applies` then, so show `not_compared` next to it.
- **A field that nothing reads is refused** (`unknown_field`), because it would look like a check.
- A corrected incident date adds a revision. The earlier answer stays as it was.

## Interface for dossiers (#19)

`invalidations` returns `{ claim_id, cause, state, record_id, effective_at, known_at, affected_dossier_ids }`. The dossier schema belongs to #19 (open pull request #44) and is not defined here. Its events use the same `claim_id`, `cause`, dates and `affected_dossier_ids`, and add `source_ids`. The two are not wired together yet, because that interface can still change.

## Research gaps

Last verified 24 December 2026. Commits are in `checklist.mjs`.

| Question | State |
|---|---|
| How a proxy resolves its code, and beacon behaviour | Cited: ERC-1967 |
| Facets and shared storage | Cited: ERC-2535 |
| Why identical logic can have different bytecode | Cited: Solidity metadata documentation |
| Role and timelock administration, initializers | Cited: OpenZeppelin Contracts v5.4.0 |
| Remediation review, governance dates, oracle, bridge, liquidity and incident items | **Gap.** Review questions by judgment, without a cited standard |
| Reviewed audit reports, incident timelines and control records for real protocols | **Gap.** None supplied through an approved intake |
| The three programme research documents listed in issue #20 | **Gap.** Not accessible to this session, so not read or used |

## Limits

- One very long chain of dependencies takes more than linear time: 0.3 s for 3,200 in a row and 1 s for 6,400.
- One code hash per deployment, so a diamond with several facets stays `proxy_unresolved`.
- Records are trusted as entered. Signature and publisher checks belong to the knowledge release (#8).
- All fixtures are synthetic. No real protocol was assessed.

Exact revision, commands and counts: [last recorded run](../replay/README.md#last-recorded-run).

Rollback: revert the pull request that added a change. To take the whole module out, see [what has to go with it](../replay/README.md#taking-a-module-out).
