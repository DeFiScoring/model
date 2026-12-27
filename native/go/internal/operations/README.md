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

## Known defect: a late request can create something twice

The JavaScript has it too, and the port keeps it, so that both give the same answers. A request to make a branch or a draft pull request times out, and is sent again after 40 seconds. If a rollback then removes the second result while the first request is still on its way, the first one is no longer refused and makes the object again. The rollback finds it and removes it as well.

In 5,000 random workflows (seeds 1000 to 3499 and 500000 to 502499) this happened 6 times. Nothing was left behind, and no effect was unauthorized. Seed 777042 shows it. To wait 150 seconds before the first removal cuts 6 to 1, but changes the times in the recorded answers. That is a change of its own.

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
