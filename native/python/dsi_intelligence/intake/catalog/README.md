# Research catalogue (#5)

Turns a read-only capture of the research folder or the Master Register into a private snapshot, and gives every tab a disposition.

**Status:** tested with synthetic data only. No real Drive file or register tab has been read by this code. The 95-tab baseline comes from the pinned website documentation. Six import tabs and one held tab have public names. The other 88 are known only by count, so they are held as `unreviewed_tab` until a reviewer records a decision in the private overlay.

| File | Purpose |
|---|---|
| `snapshot.py` | Captures a workbook or folder through a read-only port that the caller supplies. It reads the list twice and refuses a partial or mixed read |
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

## Not connected yet

`capture_folder()`, `decide_alias()` and `to_upstream_bundle()` are tested functions without a command. They need a separately approved read-only exporter.
