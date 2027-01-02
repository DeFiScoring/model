# Simulated engineering lifecycle

`native/go/internal/operations` replaces `src/operations`. States, transitions, refusal codes, scenarios, ledger schema and stored bytes are the same, so a ledger that the JavaScript wrote verifies and goes on. `docs/operations/README.md` describes the rules for both.

| Go package | Purpose |
|---|---|
| `operations` | States, ledger, executor, simulator, reviews, CI, release, incident, workflow and audit |
| `operations/authoritytest` | The stand-in for the authority, with keys that anyone can derive. For tests and exercises only |
| `operations/evaluation` | Synthetic people, logs, 92 scenarios and measurement. It exports the `operations` command of `dsi-exercise` |

What is different:

- **Authority.** The lifecycle knows only `operations.Authority`. It asks before each effect, for each review and approval, and once more right before sending. A missing or silent authority is a refusal. Go checks no signature. That is the job of the Rust service (#114), and `Connect` asks it. Reviews are only read. An approval of a person is used up once, and the service hears how it ended. The policy of the service has no operation for the ten effects, so with the real service the first effect stops the workflow for a person (`operation_unknown`).
- **Objections outlive a halt.** After a halt of the authority, an approval has to be signed again, and an objection still holds. If the same reviewer approved after the objection and before the halt, the objection counts again until they sign once more. After a new trust policy or a withdrawn key, an objection counts no longer, and the reviewer has to sign it again.
- **`AuthorityPort` and `--authority test`.** There is no port to the JavaScript authority. `--authority test` runs the stand-in with the stricter rules listed under "Who checks the signatures". It qualifies nothing. Its `outcome_digest` never equals that of the JavaScript, which made new random keys for each run and so got another digest each time. The digest covers the last hash of each ledger, and the ledgers hold the signatures. Without that hash, all 92 scenarios and 300 random workflows ended the same in both on 27 December 2026. In Go the keys are fixed, so the digest repeats.
- **GitHub.** The simulator is the only service that the executor accepts. A test checks that no HTTP client is linked.
- **Evaluation runs in parallel.** `--workers N` sets how many workflows run at the same time. The outcome digest does not depend on it.
- **One fix.** If a worker died right after it removed the draft of a replaced release candidate, nobody could complete the workflow until the 48 hours for a decision were over. The next step now closes that record.

Parity is checked by tests against recorded answers of the JavaScript at commit `09abcca2056b20285e76b4fd2d9b312228d3aca9`: 8,198 answers of the state table, 516 workflows, 2,400 logs, and one ledger that is taken over in the middle of its work.

```bash
cd native/go
go test ./internal/operations/...
```

## A rollback waits for late requests

A request to make a branch or a draft pull request can time out, be sent again after 40 seconds, and still arrive later. Before the first removal, a rollback therefore waits until 150 seconds have passed since the last try. As long as the object is there, the service refuses the late request. The JavaScript did not wait. In 4,000 random workflows, 24 left an object behind that way, and with the wait none do. The old evaluation did not notice, because it looked before the late request arrived. Now it looks 150 seconds later.

The simulator now treats a successful retry of the same canonical operation as resolving a pending delivery. Deleting the branch after that retry leaves no older delivery that can recreate it. If no retry succeeded, the rollback still reconciles whatever the original request eventually did. This safeguard models the simulator's delivery history. A real GitHub transport would need its own reviewed reconciliation rules.

`testdata/late-request.json` holds the 16 of 516 recorded workflows that take longer now. Only their times and hashes differ.

## Review and release evidence

The connected authority signs a question built with `ReviewQuestion`. The signed input includes the candidate head, task scope, author and exact independent receipt, in addition to the repository, base, patch, reviewer and authority epochs. Rebuild the question from the ledger view before submitting a signed review to the workflow. Earlier patch-only approvals need a fresh signature. The historical mock signing modes remain available for parity fixtures.

The release digest covers the scoped revision and files, independent test receipt, required CI attempts and review decisions. The engine rebuilds the prepared packet before accepting the owner's answer, and the ledger compares the evidence again at completion. A newer passing CI run or a replacement review needs a new packet. Resolve a stop for `release_evidence_changed` with a signed resume to return to the CI gate. The new draft supersedes the old one and needs a new owner decision. An expired decision window needs a new question. The engineering bundle records approvals beside the revision and release that existed when each decision was entered in the ledger.

Run the simulator regression and repeatable mixed lifecycle workload from `native/go`.

```bash
go test -race ./internal/operations/...
go run ./cmd/dsi-exercise operations evaluate --random 100 --workers 2
DSI_AUTHORITY_BIN=/absolute/path/to/dsi-authority go test -tags authority ./internal/operations -run 'TestRealReviewCannotBeReusedWithOtherEvidence|TestReviewsWithTheRealService|TestAnApprovalOfARealPersonIsUsedOnce'
```

The Rust authority tests use synthetic principals. The lifecycle transport stays simulated. The actual patch replay jail and completion on main still require their own verification.

## Names in Go

The Go package `native/go/internal/operations` has the same calls. Each one also takes a context, and it reads the view first where the JavaScript took it as a property.

| In `docs/operations/RUNBOOK.md` | Go |
|---|---|
| `ledger.halt({ by, reason }, now)` | `Ledger.Halt(ctx, by, reason, now)` |
| `stopSubject(ledger)`, `ledger.resumeAll()` | `Ledger.StopSubject(ctx)`, `Ledger.ResumeAll(ctx, envelope, now)` |
| `adoptionSubject(ledger)`, `ledger.adopt()` | `Ledger.AdoptionSubject(ctx)`, `Ledger.Adopt(ctx, envelope, now)` |
| `engine.incident()`, `inspect()`, `resolve()` | `Engine.Incident`, `Engine.Inspect`, `Engine.Resolve` |
| `resolutionSubject(view, action)` | `ResolutionSubject(view, action)` |
| `verify().ok`, `broken_at` | `Ledger.Verify(ctx)`: `OK`, `BrokenAt` |
| `port.recover(ledger)` | `Ledger.Recover(ctx, open)`. The caller must bring the list of open approvals, because the bridge cannot list them |

Two reasons exist only in Go. `grant_for_something_else` means that the authority answered about another action: stop and look at the authority. `grant_expired` means that a grant was over before the request left: nothing was sent, and the next step asks again.
