# Research gaps (#30)

Turns open questions, source changes and dossier problems into a private, ordered queue. It fetches nothing, starts no work and changes no knowledge.

```bash
dsi-intelligence research plan BEFORE.json AFTER.json --at 2026-02-01T00:00:00Z --withdrawn IDS.json
```

The command compares two offline snapshots and prints counts. The gaps go to `DSI_HOME/research/queue`. It does not read dossiers or the release store. Code that has them calls `find_gaps()` and `open_queue()` directly.

`submit()` evaluates gaps in input order. The first occurrence adds or updates the item. Repeated evidence counts as unchanged, including earlier revisions in a retried batch. A genuinely new revision can reopen the gap. A dry run uses the same transitions and returns counts without writing. `first_seen` survives revisions. Repeated evidence for the same open revision retains its expiry.

The queue locks one chunk of 512 inputs at a time and plans it against the current verified journal. Writers can interleave between chunks. On `store_locked` or interruption, retry the same input sequence. The queue checks the complete prefix and only adds missing transitions, including a cover event if the prior write reached the gap but stopped before its cover. Counts describe the current call. A retry may report prior effects as unchanged. Keep both the journal and its external watermark when backing up the queue.

Run the resource benchmark from `native/python` with `uv run --locked python tests/research/measure_queue.py 100`. Repeat at 200 and 1,000. The script uses five synthetic runs by default and records input and result digests, decoded rows, fsyncs, process peak RSS and nearest-rank p95. The retained byte format supports the older reader. Rolling back the Python code also restores its original retry behavior.

## A gap

Each gap has an accountable role, evidence as IDs and digests, a suggested test, a criterion that closes it, a statement that keeps it open, the affected claims and an expiry date. Role, test and criterion come from one table in `gaps.py`.

| Trigger | Gap |
|---|---|
| R01 to R18 without an answer | `open_question` |
| New version, new source or missing source | `source_changed`, `source_added`, `source_missing` |
| New name or protocol ID | `identity_changed` |
| Sources disagree | `source_conflict`, flagged `copies_of_one_origin` if they share one origin |
| Rights lost, or another origin or publication date | `rights_changed`, `provenance_changed` |
| Two current claims, or a past review date | `dossier_conflict`, `review_expired` |
| Evidence revoked, or a licence ended | `evidence_withdrawn`, `rights_expired` |

## Reliability checks

```bash
dsi-intelligence research check INPUT.json --at 2026-02-01T00:00:00Z --withdrawn IDS.json
```

`INPUT.json` is private and holds any of `graph`, `records`, `uses`, `coverage`, `chain_ids` and `implementations`. The command prints counts, and the gaps go to the same queue.

| Finding | Reported when |
|---|---|
| `documentation_outdated` | A cited document is older than an upgrade or a newer version |
| `audit_superseded` | No current audit names the code that runs now |
| `claims_contradict` | Two current values, two stances on a claim, or two similar sentences with other numbers or a negation |
| `content_unlicensed` | A record is used without a grant for that use, purpose, audience and date |
| `dependency_unresolved` | A required relation or a record that others build on is missing |
| `network_uncovered` | An entry of the coverage matrix has no finding, no source or low confidence |
| `deployment_stale` | An implementation was last observed more than 45 days ago, or its review expired |
| `number_unverified` | A number has one origin and nobody verified it |
| `implementation_outdated` | Code cites a record that was replaced, changed or withdrawn, or only old code cites it |

A finding means that someone has to look. It does not say that the source is wrong. A check without its input is listed under `not_checked`. Topics with more than 150 records are not compared sentence by sentence, and that is listed too.

## Maintenance run

```bash
dsi-intelligence research maintain SCOPE.json --at 2026-02-01T00:00:00Z --dry-run
```

`SCOPE.json` is private and names everything that the run may read. Nothing is searched for. File names are relative to the scope file:

```json
{"schema": "dsi.maintenance-scope.v1", "id": "scope.nightly",
 "inputs": {"before": "last.json", "after": "now.json", "reliability": "check.json", "withdrawn": "revoked.json", "exclusion": "exclusion.json", "release": "release.json", "plans": "plans.json"},
 "history": {"clone": "CHECKOUT", "repo": "owner/name", "branch": "main"},
 "limits": {"max_gaps": 500, "max_input_bytes": 20000000}}
```

| Step | Does |
|---|---|
| `sources` | Compares the two snapshots |
| `reliability` | Runs the checks above |
| `withdrawals` | Lists relations of the graph that lost every source |
| `history` | Ends engineering memory whose commit was reverted |
| `plans` | Lists pending plans that were built on ended memory |
| `release` | Lists records whose admission no longer holds, as proposals |

- Every input is optional except the limits. A step without its input says `not_run`.
- `withdrawn` is a list of IDs, or `{ "sequence": 3, "withdrawn": [...] }`. `history` and `plans` need the second form when memory exists, because an older state would bring revoked material back. `plans` also needs the `exclusion` list of the evaluation owner.
- **`--dry-run` writes nothing**, not even an empty directory, and prints the same receipt.
- The same scope, inputs and time are one run. When it is complete, a repetition returns the stored receipt.
- After an interruption, start the same command again. Finished steps are not repeated. A step that was cut off runs again and adds nothing twice. Ctrl-C and SIGTERM stop the run between two steps.
- A failed step is named, the others go on, and the command fails. More gaps than `max_gaps` fail the step and store none of them.
- `history` reads only commits after the last run. It reads the whole branch when an entry was added, when the scope names something else, or when the last run met a commit that it did not know. `reverted` is new in this run, and `all_reverted` is the state. When the branch was rewritten, it fails. After someone has looked, use a new scope `id`, which reads the whole branch.
- The run admits nothing, releases nothing and writes nowhere outside `DSI_HOME`. Receipts hold IDs, counts and digests. They are in `DSI_HOME/research/maintenance`.

Nothing here installs a schedule. An operator can call the command from cron, with the directories of that machine:

```
17 3 * * * cd CHECKOUT && DSI_HOME=STATE dsi-intelligence research maintain STATE/scope.json --at "$(date -u +\%Y-\%m-\%dT\%H:\%M:\%SZ)" >> STATE/maintenance.log 2>&1
```

## Rules

- The same input adds nothing the second time. New evidence updates the gap or opens it again.
- Mirrors of one origin are one change.
- A new version never replaces old evidence. In a conflict, no value is preferred.
- Withdrawn material disappears from the list at once. The queue remembers it, so a later run without the list does not bring it back. A record returns only when the active release serves it again.
- A claim that lost one of its sources keeps its gap while another source is left.
- A closed gap opens again when the record that answered it is withdrawn, or when a new claim is affected.
- Text from a source is never copied into a gap. A source that contains instructions is flagged.
- Closing a gap needs a released record and a human reviewer.

`priority` counts risk and affected claims double and adds uncertainty, age and ease of checking. The weights are a judgment. The number only orders the queue.

## Rollback example

Try a run with `--dry-run` first. It writes nothing. To undo what a run added to the queue, move the queue and its watermark away together:

```bash
mv "$DSI_HOME/research/queue" "$DSI_HOME/research/queue.old"
mv "$DSI_HOME/watermarks/research-queue.json" "$DSI_HOME/watermarks/research-queue.old.json"
```

Then run with a **new `--at`**. The old time returns the stored receipt and leaves the queue empty.

The new queue does not know what was withdrawn or closed before. Pass the full `withdrawn` list again. Knowledge is not touched, because a run admits nothing.

The measured revision, commands and counts are in [ACCEPTANCE.md](../../../../intake/catalog/ACCEPTANCE.md).

## Limitations

- Titles are known for 11 of the 18 questions, because only those are public in this repository. The other seven are `null`.
- A person writes the snapshots and names the upstream group of each source.
- Facts are compared exactly. Two spellings of one date are reported as a conflict.
- Everything has been tested with synthetic sources only.
- An international name in a `url` is checked without the full Unicode tables for names. A few rare names can be judged differently from a browser. Nothing is ever fetched, and the address is only compared.
- Each submission chunk of up to 512 gaps validates the journal once. Large submissions reread the verified prefix for each chunk to see any writes by another process.

## Several processes

Processes that share one queue store each gap once, and one of them closes it. A process that meets a lock is refused with `store_locked` and has to ask again. The JavaScript version checked before it took the lock, so next to it a gap can be stored twice. That changes no answer. Both versions read and write the same files.

## Measuring

`python tests/research/measure.py` measures intake, release, graph, memory and research at two sizes. With `--compare` it runs memory and research in both versions. It proves no limit.

## Who decided

A decision names a person but proves nothing. Pass `authenticate(envelope, {"purpose": ..., "subject": ..., "at": ...})` to `open_queue()`. It checks the proof and returns the decision, or raises. The purpose is `gap_close`. Without it, no gap can be closed. Tests pass `simulated=True`, and the closure is then listed with `authenticated: false`.

`GapClosure` records the exact private authority request and completed attempt. Supply `standing=service.reference_standing` when opening a queue for reuse. For `research plan`, `check` or `maintain`, the operator can supply `--authority FILE` with the private `dsi.authority-host.v1` file for the installed authority. These commands use the read port and never call its signer. A withdrawn closure appears as open with `closure_status: decision_withdrawn`. An unavailable check appears as `decision_unknown`. A legacy closure without an authority reference appears as `decision_unbound` and needs a fresh review. The prior closure stays in the journal.

A gap reopened by a confirmed withdrawal needs a fresh review under a distinct authority request. A temporarily unknown closure remains unresolved for planning and blocks a replacement closure with `closure_standing_unknown`. Once the authority recovers, the prior closure can stand again. A maintenance run rechecks the standing of pending plans even when the scope, files and as-of time match a prior run. The report includes stale plan reasons and omits the private request and review evidence.
