# Research catalogue (#5)

Turns a read-only capture of the research folder or the Master Register into a private snapshot, and gives every tab a disposition.

**Status:** tested with synthetic data only. No real Drive file or register tab has been read by this code. The 95-tab baseline comes from the pinned website documentation. Six import tabs and one held tab have public names. The other 88 are known only by count, so they are held as `unreviewed_tab` until a reviewer records a decision in the private overlay.

| File | Purpose |
|---|---|
| `snapshot.py` | Captures a workbook or folder through a read-only port that the caller supplies. It reads the list twice and refuses a partial or mixed read |
| `observations.py` | Checks an offline pair of folder observations and appends complete captures to the private revision history |
| `reconcile.py` | One line for each observed, missing or renamed tab. Anything new, renamed, hidden, duplicated or with a changed header is held for review |
| `catalog.py` | Append-only revision history and reviewed alias decisions |
| `tab-policy.v1.json` | Dispositions for the tabs whose names are already public |
| `required-exports.v1.json` | The 16 exports that the owned issues name, by topic. Two topics have no public title yet |
| `inventory.py` | Compares a downloaded folder with that list and with its last inventory, and drafts a manifest with every file on hold |
| `synthetic.py` | A made-up register and a faulty exporter for the tests |
| [`EXPORT-REQUEST.md`](EXPORT-REQUEST.md) | What has to be exported, why, and which permission is missing |
| [`ACCEPTANCE.md`](ACCEPTANCE.md) | Evidence for each criterion of the research issues, and what is still open |
| `upstream_bundle.py` | Writes an export that the website's register importer accepts |

## Use

The owner downloads the register as `.xlsx`. This module has no credential and makes no request.

```bash
uv run dsi-intelligence intake register /path/outside/git/register.xlsx
```

The command prints counts and reason codes. The full reconciliation stays in the research store. It exits with 1 while a tab needs review, the number of tabs differs from the baseline, or no reviewer has accepted a snapshot yet.

For the documents, download the folder and name the person who did it:

```bash
uv run dsi-intelligence intake inventory /path/outside/git/folder --exported-by NAME
```

It prints counts, the required exports that are missing and the ones that were found. File names stay in the research store, with the draft manifest `draft-manifest.json`. A title that matches does not prove its revision, so a found export says `found_revision_unconfirmed`. The command exits with 1 until every required export is there. A second person then sets access class and disposition for each file, and `intake import DIR --manifest FILE` reads the result.

To review the held tabs, put `tab-overlay.json` in the research store:

```json
{"schema": "dsi.tab-overlay.v1", "exported_by": "NAME", "tabs": {"TAB": {"disposition": "import", "reason": "WHY", "id_column": "ID", "reviewer": "OTHER NAME", "reviewed_at": "2026-01-05T00:00:00Z"}}}
```

To accept a snapshot as the new baseline, for example after a reviewed rename, add its `content_digest` from the command output:

```json
{"accepts": {"content_digest": "DIGEST", "reviewer": "OTHER NAME", "reviewed_at": "2026-01-05T00:00:00Z"}}
```

Until then every run compares with the last accepted snapshot, or with the published count of 95.

A hidden tab stays held unless its entry has `"hidden_reviewed": true`. The reviewer must not be the exporter. The overlay cannot change a disposition from the public policy.

## Drive folder observations

An authorized exporter lists the tree twice using read-only access. It gathers the full child inventory for each reachable folder and preserves the root ID, revision or bytes digest, and modification time. Its private JSON uses `dsi.drive-folder-export.v1`, with `root_id`, UTC `captured_at`, and `before` and `after` maps keyed by folder ID. Every mapped value has `complete`, `child_count`, and `items`. Items have `id`, `name`, and `kind` (`file`, `folder`, or `shortcut`), with optional `mime`, `revision`, UTC `modified_at`, `bytes` and `sha256`. Shortcuts are recorded without dereferencing their targets. Keep the two original observations outside Git.

```bash
uv run dsi-intelligence intake catalog "$PRIVATE_OBSERVATIONS"
uv run dsi-intelligence intake inventory "$PRIVATE_EXPORT" --exported-by "$EXPORTER" --bind-catalog
```

The catalogue refuses missing folders, incomplete listings, conflicting placements and changes between observations. It uses opaque source keys and records names, parents, lineage, and revision history in `drive-folder-catalog.json` in the private research store. Reports give aggregate counts. Equal bytes under separate keys remain distinct records. A disappearance is reported for review and leaves prior evidence in the history.

The optional binding step requires one catalogued root and an exact match between the file paths, sizes and exported-byte digests of the local export and its latest checked observation. This works for exports whose metadata includes the names and digests of the files as delivered. For example, separately generated Office exports may require the exporter to record the delivered filename and digest. Drive metadata without a delivered-byte digest can be catalogued. It cannot verify a local document. Sources start held. A subsequent change of provider revision requires a new review, even when the bytes match. If a newer observation arrives after inventory, repeat inventory before approved import.

### Synchronization and recovery

Keep using the same approved folder root. A complete unchanged capture advances the observation time without adding another
content revision. A delayed conflicting capture is refused, including one taken in the gap between a content change and a
later unchanged capture. A different root requires a separately reviewed store.

The capture command records the digest of the complete catalogue in
`DSI_HOME/watermarks/research-drive-catalogue.sha256` before replacing the current catalogue. Candidate and citation reads,
bound inventory and imports stop when the catalogue is missing, restored to older bytes or inconsistent with the retained
watermark. If writing the catalogue was interrupted, use the same paired observation to finish the marked transition. If the
current catalogue was lost, restore the matching catalogue from a separately retained copy. Keep the latest watermark when
restoring the research directory. Existing catalogues receive a watermark when an operator records the next verified observation.

Use the current published catalogue, exact provider revision and delivered bytes before admitting new derivatives. The
intake can propose release withdrawals. The existing independently signed notice remains required to revoke a published
generation, invalidate cached context and retire derived release artifacts.

The runtime consumes only the operator's offline observation file. An independent real-data rehearsal still needs the currently authorized export, the original register, and a second reviewer. The tests use invented register tabs, titles, IDs and values. The public 95-tab count and available sheet names shape the fixture.

`decide_alias()` and `to_upstream_bundle()` remain library interfaces for reviewed crosswalks and the product importer.
