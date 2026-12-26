# Knowledge releases (#8)

Only independently admitted text from a signed, current release can be retrieved.

```
candidate passage (#7) + use grant + human decision -> record -> signed release -> view() -> retrieval (#12)
                                                                     signed notice -^
```

| File | Purpose |
|---|---|
| `record.mjs` | Checks the grant, the decision, the reviewer's independence and the citation, then builds a record |
| `wire.mjs` | Builds and checks manifests and revocation notices, and computes what a revocation removes |
| `envelope.mjs` | Verifies Ed25519 envelopes. The signing key stays outside DSI |
| `store.mjs` | Stages, verifies and switches releases, applies notices, and serves passages |
| `impact.mjs` | Maps a record to every chunk, vector, cache, memory, draft, plan and answer derived from it |
| `gate.mjs` | Builds a release only when the authority ledger (#47) confirms the admission of every record and nobody has withdrawn it. `admissionOf()` reads the private admission log |
| `prepare.mjs` | Says for each passage what is missing before a release, and proposes withdrawals. `dsi release prepare` |
| `admissions.mjs` | Private log of admissions. It connects them to the authority ledger through `createAdmission()` |
| `corpus.mjs` | Corpus manifest for the evaluation owner, and exclusions from the report that comes back |
| `exclusion.mjs` | Port for evaluation exclusions. Without a list from #4, nothing is admitted or served |

## For the evaluation owner (Session 06)

1. The runtime writes `corpusManifest({ view, chunks })`: IDs, digests, source, lineage, family, access class and permitted uses of every entry. It holds no text. Digests of private text are private too, so it stays in private storage.
2. The evaluator runs `scan()` from `evaluation/protocol/contamination.mjs` where the answers are, with `scanInput()` as the corpora.
3. `corpusReport(scan, manifest)` keeps only the IDs of contaminated entries. It refuses a scan that skipped an entry, read another version, had malformed input was changed, used other settings or did not look for the answer of every protected case. The evaluator passes the settings and the case IDs. `answers_too_short_to_find` counts answers that a text search cannot find. It reads scan formats 3 and 4 and refuses any other. `cases_without_canary` counts protected cases whose paraphrase would not be found, or is `null` when the scan does not say.
4. The runtime calls `exclusionFrom(report, manifest, …)`. The entry, its source and its whole task family leave release, view and retrieval. Earlier exclusions stay.

The scanner finds literal and near-literal copies. A clean report does not prove that a corpus has no paraphrased answer.

## Website compatibility

Manifests, notices, envelopes and records have the website's wire format. The website's client drops the document locator, and its context assembler accepts only Git lines. Here the citation travels inside `data.citation`, so a document keeps its own locator and never gets a Git line number. The compatibility test runs against a website checkout when `DSI_WEBSITE_REPO` is set. No website code is imported.

## Rules

- Every `view()` checks the signature, manifest, object digests, notice, grant and exclusions again. Nothing is trusted because it was checked before.
- A record names one use grant. `embedding` is a separate right from `rag`.
- A revoked record removes everything that depends on it. Other records stay.
- Revoking a source reaches every record below it, through `lineage`. `buildNotice()` needs all records that were ever released for that. Pass them as `records` for single IDs too. Then an ID that no release holds is refused. Without them it is accepted and revokes nothing.
- `revoked()` reads every generation on disk, so a descendant stays withdrawn after a later release without it. Keep old generations: when one is lost, `revoked()` refuses until it is restored.
- `outdated()` lists released records whose source was corrected or withheld, or has other labels or parents now. For new labels, only that version of the record is revoked, so it can be admitted again. Nothing revokes them automatically: put them in the next notice. After the notice, give `revoked()` to the impact map before you activate the new version, because the list no longer has the ID after that.
- `admit()` compares the candidate with the source store as it is now.
- After a revoked key, apply the next notice and a new release with the new key. Text stays blocked in between.
- Callers run `recheck()` after they compute an answer and before they show it.
- The watermark file is stored outside the release directory and names the active generation. A restored release store cannot serve an older release. It refuses until the current notice and generation are there again. The same signed files repair a damaged notice, also after it expired, and a damaged or lost generation of any age. Back up the two separately.
- A source that says `verified`, `rejected` or `superseded` keeps that label in `source_state`. Admission does not change it.

## Limitations

- The subject that a reviewer signs is `dsi.admission-subject.v2`. It now also covers family, original IDs and the instruction warning. A decision for v1 has to be made again. None exists outside tests.
- No real key, grant, decision or release exists. All tests use throw-away keys and synthetic text.
- The code cannot prove that a named reviewer is a different person. It compares identities only.
- A person with write access to both the store and the watermark can roll both back. A notice expires after two days at most, which limits this.
- Rollback: a signed notice with `rollback_to` returns to a stored release. Without a target, nothing is served.

## Rollback example

Revoke the bad generation, and name the stored one to return to:

```js
const notice = buildNotice({
  previous, channel, issued_at, expires_at,
  add: { generations: [{ generation: 2, reason_code: "incorrect" }] },
  rollback_to: { generation: 1, manifest_sha256 },
});
store.applyNotice(sign(notice));
```

The tests of "rollback" in `test/knowledge/release.test.mjs` run this.

## Who decided

A decision names a person but proves nothing. Pass `authenticate(envelope, { purpose, subject, at })` to `admit()`. It checks the proof and returns the decision, or throws. The purpose is `knowledge_admit`. Without it, `admit()` refuses. Tests pass `simulated: true`, and the record then says `decision_checked: false`. That field is a note for the reader and no proof. Such a record can only go into a test release: `buildRelease()` needs `simulated: true` and the channel `synthetic`, and a store of any other channel refuses the record. The signer still has to use `buildProvenRelease()`, because someone with the release key could write `true` into the field. `principal(name)` maps the free-text `exported_by`, `granted_by` and the rights `reviewer` to registered IDs. The exporter can be neither of the two reviewers. Without it, the self-review check compares spellings only.

`buildProvenRelease()` builds every other release. It asks `standing()` of the authority ledger ([#47](https://github.com/DeFiScoring/model/issues/47)) about each record, so a decision that was withdrawn later stops the release.
