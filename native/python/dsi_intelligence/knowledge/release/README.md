# Knowledge releases (#8)

Only independently admitted text from a signed, current release can be retrieved.

```
candidate passage (#7) + use grant + human decision -> record -> signed release -> view() -> retrieval (#12)
                                                                     signed notice -^
```

| File | Purpose |
|---|---|
| `record.py` | Checks the grant, the decision, the reviewer's independence and the citation, then builds a record |
| `wire.py` | Builds and checks manifests and revocation notices, and computes what a revocation removes |
| `envelope.py` | Verifies Ed25519 envelopes. The signing key stays outside DSI |
| `store.py` | Stages, verifies and switches releases, applies notices, and serves passages |
| `impact.py` | Maps a record to every chunk, vector, cache, memory, draft, plan and answer derived from it |
| `gate.py` | Builds a release only when the authority ledger (#47) confirms the admission of every record and nobody has withdrawn it. `admission_of()` reads the private admission log |
| `prepare.py` | Says for each passage what is missing before a release, and proposes withdrawals |
| `admissions.py` | Private log of admissions, and what the authority needs to run one: `logged_admission()` |
| `corpus.py` | Corpus manifest for the evaluation owner, and exclusions from the report that comes back |
| `exclusion.py` | Port for evaluation exclusions. Without a list from #4, nothing is admitted or served |

## Command

`dsi-intelligence release prepare INPUT.json --at TIME` prints counts of what is missing. `INPUT.json` holds `purpose`, `audience` and optionally `grants`, `framings`, `exclusion` and `decisions`. Exit code 0 means that every passage is admitted and nothing has to be withdrawn, 1 that something is missing. It admits nothing and signs nothing. [`dsi-intelligence approvals`](../../approvals/README.md) admits a passage that a person approved. There is no command that signs or activates.

## Stores

| Place | Content |
|---|---|
| `DSI_HOME/research` | Source store of the intake (read), and the private file `release-worklist.json` (written, mode 0600) |
| `DSI_HOME/research/admissions` | Admission log. Its watermark is `DSI_HOME/watermarks/admissions.json` |
| `dir` and `watermark` of `open_release_store()` | Generations, notices, and the watermark outside of `dir`. The caller chooses both |

The JavaScript implementation reads and continues the same stores, and the reverse. Both take the same lock.

## For the evaluation owner (#4)

1. The runtime writes `corpus_manifest(view=, chunks=)`: IDs, digests, source, lineage, family, access class and permitted uses of every entry. It holds no text. Digests of private text are private too, so it stays in private storage.
2. The evaluator runs the contamination scan of the evaluation where the answers are, with `scan_input()` as the corpora.
3. `corpus_report(scan, manifest, parameters=, case_ids=)` keeps only the IDs of contaminated entries. It refuses a scan that skipped an entry, read another version, had malformed input, was changed, used other settings, has a finding that cannot be read, or did not look for the answer of every protected case. The evaluator passes the settings and the case IDs. `answers_too_short_to_find` counts answers that a text search cannot find. It reads scan formats 3 and 4 and refuses any other. `cases_without_canary` counts protected cases whose paraphrase would not be found, or is `null` when the scan does not say.
4. The runtime calls `exclusion_from(report, manifest, version=, previous=)`. The entry, its source and its whole task family leave release, view and retrieval. Earlier exclusions stay.

The scanner finds literal and near-literal copies. A clean report does not prove that a corpus has no paraphrased answer.

## Website compatibility

Manifests, notices, envelopes and records have the website's wire format. The website's client drops the document locator, and its context assembler accepts only Git lines. Here the citation travels inside `data.citation`, so a document keeps its own locator and never gets a Git line number. Python compares signed formats with the frozen DSI JavaScript implementation, which has a test against a website checkout. The Python view also checks parent rights and review windows before exposing any descendant.

## Rules

- Every `view()` checks the signature, manifest, object digests, notice, grant, review window and exclusions again.
- A record names one use grant. `embedding` is a separate right from `rag`.
- A dependent passage requires every parent to be currently eligible for the requested use, purpose and audience.
- A revoked record removes everything that depends on it. Other records stay.
- A direct artifact withdrawal marks the artifact itself and its descendants. It persists across restart and applies if the artifact is registered later.
- Revoking a source reaches every record below it, through `lineage`. `build_notice()` needs all records that were ever released for that. Pass them as `records` for single IDs too. Then an ID that no release holds is refused. Without them it is accepted and revokes nothing.
- `revoked()` reads every generation on disk, so a descendant stays withdrawn after a later release without it. Keep old generations: when one is lost, `revoked()` refuses until it is restored.
- `outdated()` lists released records whose source was corrected or withheld, or has other labels or parents now. For new labels, only that version of the record is revoked, so it can be admitted again. Nothing revokes them automatically: put them in the next notice. After the notice, give `revoked()` to the impact map before you activate the new version, because the list no longer has the ID after that.
- `admit()` compares the candidate with the source store as it is now.
- After a revoked key, apply the next notice and a new release with the new key. Text stays blocked in between.
- A released descendant carries the strictest access class in its verified dependency chain. Callers run `recheck()` after they compute an answer and before they show it. When a passage's grant, classification, or other returned evidence changes, rebuild answers that used that passage or any descendant.
- The watermark names the active generation. A restored release store cannot serve an older release. It refuses until the current notice and generation are there again. The same signed files repair a damaged notice, also after it expired, and a damaged or lost generation of any age. Back up the store and the watermark separately.
- During recovery, keep retrieval offline until the current signed notice and generation both verify against the separate watermark. Replay `revoked()` through the impact map before reopening retrieval. Recompute approved caches from the current `view()` and recheck any pending answer.
- A generation number is used up as soon as a correctly signed manifest arrives, also when the release is then refused.
- A source that says `verified`, `rejected` or `superseded` keeps that label in `source_state`. Admission does not change it.

## Who decided

A decision names a person but proves nothing. Pass `authenticate(envelope, {"purpose", "subject", "at"})` to `admit()`. It checks the proof and returns the decision, or raises. The purpose is `knowledge_admit`. Without it, `admit()` refuses. This package never checks a proof itself, because that is the job of the authority.

Tests pass `simulated=True`, and the record then says `decision_checked: false`. That field is a note for the reader and no proof. Such a record can only go into a test release: `build_release()` needs `simulated=True` and the channel `synthetic`, and a store of any other channel refuses the record. The signer still has to use `build_proven_release()`, because someone with the release key could write `true` into the field.

`principal(name)` maps the free-text `exported_by`, `granted_by` and the rights `reviewer` to registered IDs. The exporter can be neither of the two reviewers. Without it, the self-review check compares spellings only.

`build_proven_release()` builds every other release. It asks `standing()` of the authority ledger (#47) about each record, so a decision that was withdrawn later stops the release.

## Rollback

Revoke the bad generation, and name the stored one to return to:

```python
notice = build_notice(
    previous=previous, channel=channel, issued_at=issued_at, expires_at=expires_at,
    add={"generations": [{"generation": 2, "reason_code": "incorrect"}]},
    rollback_to={"generation": 1, "manifest_sha256": manifest_sha256},
)
store.apply_notice(sign(notice))
```

Without a target, nothing is served. `tests/knowledge/test_release.py` runs this.

## Limitations

- The subject that a reviewer signs is `dsi.admission-subject.v2`. A decision for v1 has to be made again. None exists outside tests.
- No real key, grant, decision or release exists. All tests use throw-away keys and synthetic text.
- The code cannot prove that a named reviewer is a different person. It compares identities only.
- A person with write access to both the store and the watermark can roll both back. A notice expires after two days at most, which limits this.
- The tests use a stand-in for the authority ledger. One test opens a log that the real authority of the JavaScript implementation wrote, and compares the questions to the ledger.
