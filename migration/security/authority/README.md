# Authority: from JavaScript to Rust

Issue #114. Two crates replace `policy/capabilities/` and `src/authority/`:

| Crate | Content |
|---|---|
| `native/rust/crates/dsi-policy` | Pure rules: policy, registered identities, signatures, paths, redaction. No state, no connection, `unsafe` forbidden |
| `native/rust/crates/dsi-authority` | The durable record, every decision, the service for other programs and `dsi authority` |

The behaviour to keep is that of `8ab62fa8d950cec2ebb2eb1e9961e76b23355943`, the head of pull request 101 with the corrections of the fourth security review. The JavaScript stays in place until a reviewed cutover.

## Sources

| JavaScript | Rust in `dsi-policy/src` |
|---|---|
| `src/lib/canonical.mjs` | Shared crate `dsi-contracts` (#108) |
| `src/contracts/index.mjs` for permission, decision and receipt | Shared crate `dsi-contracts`. `shapes.rs` adds that every whole number has to be exact |
| `policy/capabilities/shapes.mjs` | `shapes.rs` |
| `policy/capabilities/policy.mjs`, `policy.v1.json` | `policy.rs`, `data/policy.v1.json`. A test compares the two files byte for byte |
| `policy/capabilities/paths.mjs` | `paths.rs` |
| `policy/capabilities/approval.mjs` | `approval.rs`, `signing.rs` |
| `policy/capabilities/redaction.mjs` | `redaction.rs` |
| `policy/capabilities/untrusted.mjs` | `untrusted.rs` |
| `src/authority/envelope.mjs` | `envelope.rs`, `signing.rs` |
| `src/authority/trust-policy.mjs` | `trust.rs` |
| `src/authority/decision.mjs` | `decision.rs` |
| `src/authority/denials.mjs`, `denials.v1.json` | `denials.rs`, `data/denials.v1.json`. 20 codes that had no next step before now have one |

| JavaScript | Rust in `dsi-authority/src` |
|---|---|
| `policy/capabilities/authority.mjs` | `store.rs`, `fault.rs` |
| `policy/capabilities/broker.mjs` | `broker.rs` |
| `policy/capabilities/side-files.mjs` | `side_files.rs` |
| `src/authority/ledger.mjs` | `ledger.rs` |
| `src/authority/command.mjs` | `command.rs` |
| `src/authority/adapters.mjs` | Not here. Each adapter goes with its service. A service asks through `service.rs` |

`tests.v1.json` lists every legacy test with the native tests that cover it, or the place that it moves to. `threats.v1.json` is the threat model. A test fails when either names a test that does not exist, or when a legacy test is missing.

## Service

`dsi-authority serve worker|host` answers requests in the [shared process protocol](../../contracts/README.md). The message proves nothing about the sender. A session token, a grant, a ticket or a signature decides. **A refusal is an error of the protocol**, with its code, and never an output.

| Command | Input | Output |
|---|---|---|
| `status` | nothing | `halted`, `stopping`, `epoch`, `trust_epoch`, digests |
| `explain` | `code` | The next step for this code |
| `session.open` | `envelope`, a request signed by the actor | `session`, `session_ref`, `epoch` |
| `authorize` | `request` with `permission`, `session`, `lease`, `approval` | `grant`, `decision` |
| `redeem` | `grant_id`, the same `request` | `operation` |
| `check` | `grant_id` | `active` |
| `settle` | `grant_id`, `usage` | `charged` |
| `lease.acquire` | `session`, `worktree_id`, `base_sha`, `ttl_ms` | The lease with its `fencing_token` |
| `lease.renew` | `session`, `worktree_id`, `fencing_token`, `ttl_ms` | `expires_at` |
| `lease.release`, `lease.accept` | `session`, `worktree_id`, `fencing_token` | `released`, `accepted` |

Only with `host`:

| Command | Input | Output |
|---|---|---|
| `decision.verify` | `request`, `envelope` | Who decided and how strong that is. It permits no effect |
| `decision.objection` | `request`, `envelope` | The same for a signed `deny`, also after a stop, a restart or its expiry. Any other outcome is refused. A new trust policy or a withdrawal still ends it |
| `reviewer.standing` | `reviewer` | `active` and `trust_epoch`, while this reviewer can still decide. Otherwise `reviewer_unknown`, `reviewer_withdrawn` (also if another account of the same person is withdrawn) or `key_withdrawn` (no key counts now) |
| `operation.begin` | `request`, `envelope`, `asks` | `state`. Only `started` has a `ticket`, and only a ticket permits the effect |
| `operation.confirm`, `operation.check` | `ticket` | `confirmed`, `active`. Ask right before the effect |
| `operation.finish` | `ticket`, `state`, `result_digest`, `code` | The recorded `state` |
| `operation.outcome` | `request` | `op_key`, `state`, `attempt`. Records are never deleted |
| `operation.standing` | `request` | `standing`, while nobody has withdrawn it |
| `operation.reconcile` | `op_key`, `found`, `by` | `state`, or `wait` |

A stop, a withdrawal, a restart, a change of the clock and a new trust policy have no command here. They are in [the runbook](RUNBOOK.md).

A session ends when the key that opened it expires or is withdrawn, or when a new trust policy is adopted. Running work gets `session_key_revoked` or `trust_policy_changed` from the next `check`.

`reviewer.standing` is for choosing a reviewer. Whether an approval still counts is another question: `decision.verify` answers it before the effect, and `operation.standing` afterwards. They also notice a withdrawn key or approval.

**Nobody approves their own work through a second account.** Name everybody who made it in `authors`. The trust policy says which accounts belong to one person (`identity`), and the reviewer is refused as `reviewer_is_author`. An author without a registration is refused as `author_unknown`. A message cannot say who is behind an account.

`op_key` is the digest of `operation`, `audience`, `task_id`, `repo`, `revision`, `input_digest` and `patch_digest`. It does not name the reviewer, so two reviews of one patch share it unless `input_digest` differs. Keep the `op_key` of each started operation: `operation.reconcile` needs it.

## Local model approvals

`model_admit` accepts `local_trial`. `model_qualify` accepts `specialist_qualification`. Both are host operations in the `models` audience. The trust policy must explicitly enable the operation, purpose, issuer audience and human reviewer roles. The shipped authority still accepts only test trust identities.

Both request digests cover the same canonical statement and `patch_digest` is null. For model operations the signed authorization also contains `authors`, including the builders and evaluators identified by the operator. Additional authors discovered by the ledger still participate in the conflict check. The host must confirm the ticket before completion, even if the caller omits the request to confirm. Standing ends with the approval, key, policy permission or a withdrawal. The operator can revoke a statement by its `record-digest`.

The Python registry checks the manifest, exact task and evaluation receipts before it sends a qualification request. The ledger records the signed rehearsal decision and supplies current standing. The operator status path returns `test_authority_only` when this standing comes from the test authority. Model operations grant no publishing, scoring, hosting or deployment permission.

Run `cargo test --locked -p dsi-policy -p dsi-authority` from `native/rust`. The `measure` example accepts a `models` argument to time 24 signed synthetic decisions and check that the ledger gained exactly 24 effects. Remove the two trust policy operation entries to disable new and standing model approvals while preserving the audit history.

## Signed dataset research rehearsal

An operator enables `dataset_use` for `dataset_research` in the `datasets` audience. The rule requires a human approval and binds the authors just as model decisions do. The manifest's audience is a separate field inside the signed subject. It is the audience of the data grant. The exact subject also covers the builder, name, version, manifest digest, requested use, cutoff, release generation and digest, revocation notice sequence and digest, and expiry. The test policy grants only synthetic research use.

The Python adapter is `dsi_intelligence.datasets.authority.DatasetDecisions`. Call `request_for` with the exact manifest and the current notice from a verified release view. The consumer passes the signed envelope to `datasets.summary.summarize` with `authority` configured by the operator. The authority consumes the approval once. The summary uses the earliest rights expiry and rechecks the live release, notice and ledger before returning aggregate evidence. An earlier notice cannot be used to renew the request. A revoked signer, actor, approval, record digest, or authority epoch ends standing after reopening the authority. Changing a purpose, audience, cutoff or manifest requires a new signed decision.

Sessions 08 and 29 can use that request and standing interface at their dataset adapter boundary. The historical workflow provider in #346 needs its own approved context-use decision in addition to research rights. Training, context use and publication remain outside `dataset_research`. A callback in the version 1 compatibility path can exercise a simulation. The snapshot verifier accepts those receipts only in fixture mode. Return test summaries as synthetic and keep them out of operational readiness.

The authority stores the exact subject digest beside each new dataset or model ticket in the anchor. Verification, ticket checks and confirmation refuse a withdrawn subject. Older anchors gain the table atomically at their first new scoped operation. Resolve any older in-flight dataset or model operation through the existing reconciliation process. Its ticket cannot resume without a recorded subject. Completed records retain their existing standing check against the requested subject. Halt and reconcile in-flight work before rolling back to a binary that predates the ticket check.

Run the locked authority tests and `DSI_AUTHORITY_BIN=ABSOLUTE_PROGRAM uv run --locked pytest tests/datasets/test_authority.py` from `native/python`. The `measure` example accepts `dataset` to measure issuance and repeated standing. Removing the `dataset_use` trust operation disables new uses and standing. Remove the operator adapter configuration to return consumers to the explicit simulation path.

Rust owns the write lease. The Go scheduler keeps the waiting line and the worktree, and asks `lease.accept` immediately before it takes output over.

## Steps on GitHub

The owner decided that a person approves each step of a lifecycle on GitHub. So each of these is an operation of its own: `create_branch`, `push_commit`, `create_draft_pull`, `request_reviewers`, `create_comment`, `rerun_checks`, `create_draft_release`, `delete_draft_release`, `close_pull` and `delete_branch`. All of them still reach only the simulated GitHub, `github-mock`.

1. A session with the role `pr-submitter` and the purpose `submit` describes the step in a `dsi.permission.v1`: the operation, the tool `github-lifecycle`, the host `github-mock`, and one public input. That input is the digest of everything that defines the step, so of its arguments, the revision and the attempt.
2. A person signs a `human-approval` for the audience `operations`. Its subject has the kind `permission`, and its digest is that of the permission without `id`, times and `approval_digest`.
3. The host calls `operation.begin` with that envelope, then `authorize` and `redeem` with the envelope as `approval`, and at the end `operation.finish`.

One signature permits one step once. A second attempt, another step or other arguments need a new one. A trust policy that does not name a step refuses it with `operation_not_enabled`. A capability policy that would let a step or `pr_submit` out without an approval is refused whole (`operation-approval`). A signature lasts as long as the trust policy says for that step.

`task_effect`, a write of a task outside its worktree, has no operation. It stays refused.

## Tests

`tests/vectors.rs` compares against known answers in `tests/data/`. They were recorded by running the JavaScript at the revision above. Each file holds the input beside the answer, so a case can be replayed against that revision at any time.

| File | Cases | What has to be equal |
|---|---|---|
| `canonical` | 29 | Canonical text, digest, reviewed text |
| `strings` | 90 | Timestamps, identifiers, relative paths |
| `contracts` | 2,201 | Verdict on permissions, decisions and receipts after edits. |
| `signatures` | 85 | Signature bytes, envelope bytes, public keys, the code of every refused approval and decision |
| `policies` | 50 | Problems of edited capability and trust policies. The digest of the policy was taken again with the JavaScript when the steps on GitHub were added |
| `redaction` | 662 | Redacted text, class and detectors. The test assembles each text, so the file holds nothing that looks like a secret |
| `untrusted` | 37 | Signals, and refusals of proposals |

`tests/rules.rs` ports `test/capabilities/untrusted.test.mjs`, the path tests and the rule tests of `decision` and `denials`, and adds the refusals below.

## Differences on purpose

Each one refuses something that the JavaScript let through. None allows more.

| Input | JavaScript | Rust |
|---|---|---|
| Integer that is not exact in every reader (beyond 2^53 - 1) | Rounded without a word | Refused |
| Duplicate key in a signed statement, a policy or a proposal | Last one wins; the canonical comparison catches it for signed statements only | Refused everywhere |
| Half of a surrogate pair | Accepted | Refused |
| Base64 of a first-format signature with a second spelling | Accepted | Refused |
| Signature with a point of small order, or a key in a second spelling | Refused for envelopes only | Refused everywhere, by the strict check of `ed25519-dalek` |
| Actor who lists the approver as another name of the same person | Compared from the approver's side only | Compared from both sides |
| Unknown field of a registered principal | Ignored | Refused |

In `dsi-authority`:

| Subject | JavaScript | Rust |
|---|---|---|
| Session | Any code on the host opens one | The service opens one only for a request that the actor signed. It counts once |
| `onRevoke` | Calls a listener in the same process | Gone. Running work asks `check`, which also sees other processes |
| Refusal log, while another process finishes the same file | Could fail with a file error | Counts as finished, because the file goes only after its content is durable |
| Status during an announced stop | Exit 0 when nothing else is open | Exit 1 |
| Halt on a store that does not open | The stop file only | The same, and the command says that the halt is not recorded |

## Times

`cargo run --release -p dsi-authority --example measure`, on the four shared cores of a cloud container. The JavaScript figures are from its own report and another machine, so compare them only roughly.

| Entries in the audit | `authorize` p95 | The same in JavaScript | Full audit check p50 | The same in JavaScript |
|---|---|---|---|---|
| 100 | 1.9 ms | 3.0 ms | 0.6 ms | 1.5 ms |
| 1,000 | 1.9 ms | 3.0 ms | 2.7 ms | 2.5 ms |
| 10,000 | 2.1 ms | 2.4 ms | 17 ms | 19.7 ms |
| 100,000 | 2.3 ms | 2.4 ms | 154 ms | 187 ms |

Opening the store takes 0.4 ms at 100 entries and 15 ms at 100,000. `check` takes 0.01 ms at every size.

| Load | Whole flow of four calls | p50 | p95 |
|---|---|---|---|
| 4 writers at once | 127 per second | 30 ms | 37 ms |
| 8 writers at once | 113 per second | 65 ms | 76 ms |

A halt after that load took 2.8 ms. The process used at most 13 MB.

## Limits

- A process of the same system user can read and change the files directly (D12). Run the authority as another user than the agents. Nothing here checks that.
- The callers in Go and Python are in their own pull requests, with their own tests.
- Existing state of the JavaScript is not imported here. #116 does that.

- Redaction lowers the harm of a leak and is no boundary. See the module text for what passes.
- Only test identities work. `environment` must be `test`, as before.
- The author of the code wrote these tests. #114 asks for an independent security review, and none has happened yet.

## Tests that other issues ported

These parts of three JavaScript test files drive other services. Each was compared with its counterpart by its assertions. The Go and Python tests ran with the program of this branch.

| Issue | File below `test/authority` | Test | Native test |
|---|---|---|---|
| #114 | `paths.test.mjs` | every place that acts on a decision is listed with what it needs | `native/rust/crates/dsi-authority/tests/paths.rs`: `every_native_place_that_acts_on_a_decision_is_listed_with_what_it_needs`, with the list `paths.v1.json` |
| #114 | `queue.test.mjs` | stop: a write that ends early does not cut a refusal | Not needed: `write_all` of the Rust standard library repeats a short write, and no test can make it short |
| #115 | `services.test.mjs` | receipt keys come from the same policy | `native/rust/crates/dsi-review/tests/evidence_kinds.rs`: `one_key_cannot_belong_to_two_names`, `a_stolen_key_no_longer_counts_whoever_holds_the_name` |
| #115 | `services.test.mjs` | submission: author, verifier, other bundle and lost replies | `native/rust/crates/dsi-review/tests/submit.rs`: `nothing_is_sent_when_anything_changed`, `a_lost_reply_is_reconciled_and_a_failure_needs_a_new_approval`, `one_approval_one_draft_and_no_second_call` |
| #117 | `integration.test.mjs` | knowledge: an unsigned or self-made admission is refused, a signed one is admitted once | `native/python/tests/approvals/`: `test_a_signed_admission_is_written_once_and_its_record_can_be_released`, `test_an_admission_without_a_fitting_signature_writes_nothing` |
| #117 | `release.test.mjs` | a record that a person admitted through the ledger can be released, and says that it was checked | `native/python/tests/approvals/`: `test_a_signed_admission_is_written_once_and_its_record_can_be_released` |
| #118 | `integration.test.mjs` | memory: an experience is admitted once by a registered person | `native/python/tests/approvals/`: `test_an_experience_is_admitted_once_by_a_registered_person` |
| #118 | `programme.test.mjs` | research: a queue that never asks who decided does not close a gap with a signature | `native/python/tests/approvals/`: `test_a_service_that_never_asked_who_decided_is_not_recorded_as_signed` |
| #118 | `programme.test.mjs` | research: only a signed decision of a person who did not write the answer closes a gap, once | `native/python/tests/approvals/`: `test_a_gap_is_closed_once_by_a_signed_review`, `test_no_signature_a_foreign_signature_and_an_author_who_approves_are_refused` |
| #119 | `integration.test.mjs` | hosted stub: a consent stays used after a restart, and a timeout is not repeated | `native/python/tests/approvals/test_hosted_gate.py`: `test_a_consent_stays_used_after_a_restart`, `test_a_call_without_a_reply_is_not_repeated_with_a_new_approval`, `test_one_consent_lets_one_call_through`, `test_a_real_transport_gets_nothing`, `test_a_decision_past_the_gate_reaches_no_transport` |
| #122 | `integration.test.mjs` | scheduler: a person signs what happened to an unfinished write, and nobody can state it otherwise | `native/go/internal/orchestration/service_test.go`: `TestAPersonSignsWhatHappenedToAnUnfinishedWrite` |
| #122 | `integration.test.mjs` | scheduler: a receipt of a verifier whose key or name was withdrawn counts for nobody | `native/go/internal/orchestration/service_test.go`: `TestAWithdrawnVerifierCountsForNobody` |
| #122 | `integration.test.mjs` | scheduler: a restored store that somebody else adopted first is not adopted twice | `native/go/internal/orchestration/service_test.go`: `TestARestoredStoreIsNotAdoptedTwice` |
| #122 | `integration.test.mjs` | scheduler: a restored task store is adopted by a signed decision | `native/go/internal/orchestration/service_test.go`: `TestARestoredStoreIsAdoptedByASignedDecision` |
| #122 | `integration.test.mjs` | scheduler: a reviewer does not settle their own disagreement under a second name | `native/go/internal/orchestration/service_test.go`: `TestAReviewerDoesNotSettleUnderASecondName` |
| #122 | `integration.test.mjs` | scheduler: a settlement by another person does not count for one that failed without a refusal | `native/go/internal/orchestration/service_test.go`: `TestASettlementCountsOnlyForWhoMadeIt` |
| #122 | `integration.test.mjs` | scheduler: a settlement that somebody else overtook is not recorded as this one | `native/go/internal/orchestration/service_test.go`: `TestAnOvertakenSettlementIsNotRecorded` |
| #122 | `integration.test.mjs` | scheduler: a store that was opened without the check never yields a signed review | `native/go/internal/orchestration/service_test.go`: `TestAStoreWithoutTheCheckNeverYieldsASignedReview` |
| #122 | `integration.test.mjs` | scheduler: only a person settles a disagreement, once | `native/go/internal/orchestration/service_test.go`: `TestOnlyAPersonSettlesADisagreementOnce` |
| #122 | `integration.test.mjs` | scheduler: reviews need a signature, for this task, and are recorded as what they are | `native/go/internal/orchestration/service_test.go`: `TestReviewsNeedASignatureForThisTask` |
| #122 | `integration.test.mjs` | scheduler: two names of one reviewer are still one review | `native/go/internal/orchestration/service_test.go`: `TestTwoNamesOfOneReviewerAreOneReview` |

What differs:

- **Verifier.** A receipt has no signature of its own any more. The verifier signs a decision that names the digest of the receipt, so nobody else can bring the receipt in. A withdrawn key or name then refuses the decision itself.
- **Settlement.** The old adapter guessed from the events whose settlement the store had taken. The Go store knows how its own change ended, so the five cases of the guess became two: somebody else settles first, and the store fails after the approval was used.
- **Gap.** The rules for a second account of one person and for a changed policy are tested here, in `tests/ledger.rs`. The rule that only released records close a gap is tested with the queue, in `native/python/tests/research/test_research.py`.

## Calculations

The operation `domain_calculate` (#214) lets a role ask `dsi-domain-tools` for a calculation. It has one tool, `domain-tools`, and no workspace, destination or write. The tools file has to name the exact program, and `dsi-domain-tools pin` prints that entry. Only this program asks for the operation. A caller that asks as well pays twice.

The operation changed the digest of the policy. Identities and approvals that are bound to the older digest have to be signed again.
