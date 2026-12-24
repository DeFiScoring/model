# Shared contracts

Status: provisional until a second reviewer approves them. Owner: #2.

Six contracts cross module boundaries. The schemas are in `contracts/schemas/`. `src/contracts/index.mjs` validates them and also applies rules that JSON Schema cannot express.

| Contract | Purpose | Rules beyond the schema |
|---|---|---|
| `dsi.task.v1` | Bounded work: target revision, scope, budget, lease and state | A read-only task has no write scope or lease. A running writer has a lease. A terminal state has a reason and no lease |
| `dsi.evidence.v1` | One fact with provenance | Model output is never trusted or self-vouched. Admitted evidence has a citation or a parent |
| `dsi.citation.v1` | A locator that can be resolved and re-hashed: Git, document or GitHub | Ranges are ordered and not empty. Documents never carry Git line numbers |
| `dsi.permission.v1` | A request to the capability broker | Unknown operations are the broker's to deny |
| `dsi.decision.v1` | A verdict on one exact subject digest | Only a human gives a human approval. A model never decides a permission |
| `dsi.receipt.v1` | What was run and what happened | Counts and result must follow from the checks. An independent verifier is not the author |

## Task states

`proposed → scoped → leased → running → verified`, `rejected`, `awaiting_human` or `expired`. The terminal states are `verified`, `rejected` and `expired`. A cancelled task is `expired` with the reason `cancelled`. Issue #16 owns the transitions.

`verified` means that the recorded checks passed. It is not an approval to submit or merge.

## Digests and time

A digest is SHA-256 over canonical JSON: keys sorted by code unit, no whitespace. `src/lib/canonical.mjs` refuses values that JSON would drop. Times are UTC, and impossible dates are refused. `decisionAllows()` checks the kind, subject digest, outcome and validity period together. Use it instead of reading `outcome`.

## Changes

- Before the first consumer merges, a v1 schema can change by pull request to #2.
- After that, a breaking change needs a new file such as `task.v2.schema.json`. Both versions stay until every consumer moves.
- #3 may ratify or change `permission` and `decision`. #5 to #8 may ratify the document citation. Until then those parts are explicit provisional contracts.

## Private data

`stateRoot()` resolves `DSI_HOME`, or the XDG state directory, and refuses any location inside a Git checkout. Stores are separate directories with owner-only permissions: research, code index, attempts, verified experience, financial validation, receipts, tasks and GitHub snapshots. The blind evaluation store has separate custody and no name here.
