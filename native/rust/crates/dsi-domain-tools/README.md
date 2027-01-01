# dsi-domain-tools

Part of [#214](https://github.com/DeFiScoring/model/issues/214). The bridge between the Python specialists and the Rust calculations. It gives no score, grade, probability, approval or advice, and no model is qualified by it.

A specialist sends a typed question. The Rust authority decides whether the session may ask. An existing engine calculates, and the answer comes back with a receipt. This crate has **no formula of its own**: `src/methods` reads the input and calls `dsi-finance`, `dsi-risk`, `dsi-chain` or `dsi-assurance`. The Python client is in [`native/python/dsi_intelligence/domain_tools`](../../../python/dsi_intelligence/domain_tools/README.md).

## Commands

| Command | Purpose |
|---|---|
| `dsi-domain-tools methods` | The catalogue as JSON: 54 methods with units, rounding, assumptions and sources, and the list of what is not supported |
| `dsi-domain-tools pin` | The entry of this program for the tools file of the authority |
| `dsi-domain-tools serve --state DIR --anchor DIR --policy FILE --tools FILE` | Answers `methods` and `calculate` over [version 1 of the process protocol](../../../../migration/contracts/README.md) |

The four paths come from the operator. No message can name a file, a program, a chain endpoint or an address.

## A question: `dsi.domain-call/1`

Every field has to be there. `null` is allowed where the table says so. An unknown field is refused, at every depth of the input. The one exception are the `marks` of `chain.finality`: a mark that is left out counts as not seen, which never makes a block more final. `tests/pack.rs` tries an unknown field and a missing field in every object, and lists where one may be missing.

| Field | Meaning |
|---|---|
| `method`, `method_version` | A name and version from the catalogue |
| `as_of` | The moment that the question is about. Evidence and messages from later are refused |
| `chain_id` | CAIP-2 name of a chain that `dsi-chain` knows. `null` for a method that is not about one chain |
| `revision` | The commit that the caller works with, 40 hex digits |
| `numeraire` | The unit of account, for methods about values. `null` for the others |
| `max_age_seconds` | How old an observation may be |
| `evidence` | 1 to 256 entries: `id`, `digest`, `basis` (`observed` or `assumed`), `chain_id`, `block`, `finality`, `observed_at`, `known_at`. Digests and times, and never a link or a text |
| `input`, `input_digest` | The fields of the method, and their digest |

Amounts, prices and fractions are text, such as `"100"`, `"0.05"` or `"3/2"`. A JSON number has to be a whole one that every language keeps. Anything else is `number_not_exact`.

### Explicit bindings in version 2

`dsi.domain-call/2` retains the fields above and requires `binding`. The binding contains `units` from the exact method version, `engine` with the registered `version` and binary `digest`, and `deployment`. For an aggregate or scenario, set `deployment` to `null`. A deployment contains `id`, `chain_id`, `block` with `position` and `hash`, and `evidence_digest`. An observed evidence entry must match that digest, chain and block, and name the same `deployment_id`. When the method's input supplies a deployment ID or block, it must also agree. The caller supplies the deployment identity from admitted evidence.

Rust validates the requested units and engine before producing a result. The `dsi.domain-receipt/2` receipt echoes the exact binding and retains the call, input, result and receipt digests. The process protocol stays at version 1, and valid version 1 domain calls retain their original canonical receipts.

## An answer

| `state` | Meaning |
|---|---|
| `calculated` | The whole result |
| `partial` | A part, and `reason` says what is missing, for example `price_stale`, `not_converged` or `history_incomplete` |
| `abstained` | No number, and `reason` says why: `evidence_conflict`, `evidence_stale`, `evidence_not_final`, a missing price, or a value that does not fit in the integer of the contract (`u256_overflow`, and `u64_overflow` for an index or a rate of Comet) |

A question that is wrong in itself is an error with a code, and does not take the other questions of its message away.

The receipt (`dsi.domain-receipt/1`) repeats what the result rests on: program version and digest, method with version, units, rounding, assumptions and sources, times, chain, evidence, and the digests of question, input and result. `basis` is `scenario` as soon as one input is assumed. **Equal questions to equal programs give equal receipts, byte for byte.** So a receipt needs no signature to be checked: `DomainTools.repeat` in Python asks the same question again and compares. What the authority decided is in a separate block, because that changes with each request. This receipt describes a calculation. It is not a verification receipt (`dsi.receipt.v1`) and proves no independent review.

## Authority and limits

- Every message needs an open session and the operation `domain_calculate`. The tools file has to name this exact program: its version and the SHA-256 of its own file.
- The roles are `defi-researcher`, `protocol-specialist`, `contract-assurance-analyst`, `quant-researcher` and `financial-mathematician`. The highest class of the input has to be inside the clearance of the role.
- At most 64 questions in a message, 6 MiB of answers, and 2 minutes. An input is at most 1 MiB, and 4 MiB for the chain methods.
- The service checks the serialized answer budget as each result arrives. A batch that exceeds the budget returns a typed error.
- The service checks the deadline and caller before reserving an authority grant and before starting the calculation worker.
- In a look-through and in a dependency graph every name can come back once for each thing behind it. When that could be more than 6 MiB, the question is refused before it is calculated (`too_many_combinations`).
- A running calculation asks the authority every 50 ms. A halt, a withdrawn session, the deadline, or a caller that is gone ends it. The program then refuses further calculations until it is started again, because a thread cannot be stopped from outside.

The caller states the finality of its evidence. `chain.finality` can work it out, but nothing here compares the statement with a chain.

## How the numbers were checked

| Reference | Written by | Cases through this program |
|---|---|---|
| `oracle.v1.jsonl` | Independent Python of #125 | All 700, in 14 families |
| `risk-reference.v1.jsonl` | Independent Python of #112 | 840 of 924, in 14 of 17 kinds. The others are statistics and one protocol fee, which have no method |
| `tapes.v1.jsonl`, `assurance.v1.jsonl` | Recorded answers of the replaced code | Every tape without a refused message, also in two halves with a restart; every register question that has one time |
| `aave-contracts.v1.jsonl` | The published contracts of Aave v3.3 to v3.6 themselves, compiled and asked in a local virtual machine ([how](../../../../migration/domain/finance/README.md#the-published-contracts)) | 720: seizures, rates and interest |
| `tests/by_hand.rs` | Worked out by hand from the rule | One or more cases for each other method |

`domain-calls.v1.jsonl` and `domain-answers.v1.jsonl` hold 268 synthetic questions, at least one for every method, and the whole answer to each. They are for programs that ask this one, for people who recalculate it, and for `tests/pack.rs`, which notices any change. The answers were made by this crate, so they are no evidence that a number is right.

[COVERAGE.md](COVERAGE.md) has one row for each method. `tests/contract.rs` covers what is refused, `tests/service.rs` the real program with a real authority.

## Speed

`cargo run --release --example measure` for the calculation alone, and `native/python/tests/domain_tools/measure.py` for what Python waits for. On a virtual machine with 4 cores, on 2026-12-27:

| Calculation alone | Size | Median | At twice the size | Peak memory |
|---|---|---|---|---|
| Swap in a pool | 1 | 0.06 ms | | 5 MiB |
| Look-through | 1000 holdings | 2.2 ms | 4.2 ms | 8 MiB |
| Liquidation cascade | 200 accounts | 4.7 ms | 9.8 ms | 8 MiB |
| Forced selling | 200 accounts | 3.9 ms | 7.1 ms | 9 MiB |
| Seizure of one position | 1 | 0.02 ms | | 9 MiB |
| Price of liquidation | 200 assets | 0.6 ms | 1.3 ms | 9 MiB |
| Recursive borrowing | 32 rounds | 2.8 ms | 12.3 ms | 10 MiB |
| Clearing of debts | 40 nodes | 0.8 ms | 1.8 ms | 8 MiB |
| Replay with reorganizations | 1000 blocks | 15 ms | 34 ms | 24 MiB, then 42 MiB |

Recursive borrowing grows faster than its size, because each round makes the exact fractions longer. More than 64 rounds are refused.

| From Python, one process for each message | Median | 95th percentile | Calculations in a second |
|---|---|---|---|
| Start and catalogue | 15 ms | 18 ms | |
| 1 calculation | 18 ms | 20 ms | 56 |
| 32 in one message | 31 ms | 39 ms | 992 |
| 64 in one message | 46 ms | 58 ms | 1,336 |
| 1 calculation, 4 callers at once | 41 ms | 73 ms | 88 |

This is the release program after `strip`. With its debug information it is 62 MB instead of 8 MB, and one calculation takes 64 ms, because the program hashes itself at the start.

**No PyO3 or Maturin.** Most of the wait is the start of a process, and a message with many questions already removes it. A native module would also put the calculation inside the Python process, where a deadline cannot stop it.

## What is missing

- What [COVERAGE.md](COVERAGE.md) lists under `No method`, with the reason for each.
- The estimators of `dsi-risk` (volatility, tails, correlation) are not offered. They use floating point, and they belong to the laboratory of the specialists.
- No independent person has reviewed this crate.
