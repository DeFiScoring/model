# Research catalogue (#5)

Turns a read-only capture of the research folder or the Master Register into a private snapshot, and gives every tab a disposition.

**Status:** tested with synthetic data only. No real Drive file or register tab has been read by this code. The 95-tab baseline comes from the pinned website documentation. Six import tabs and one held tab have public names. The other 88 are known only by count, so they are held as `unreviewed_tab` until a reviewer records a decision in the private overlay.

| File | Purpose |
|---|---|
| `snapshot.mjs` | Captures a workbook or folder through a read-only port that the caller supplies. It reads the list twice and refuses a partial or mixed read |
| `reconcile.mjs` | One line for each observed, missing or renamed tab. Anything new, renamed, hidden, duplicated or with a changed header is held for review |
| `catalog.mjs` | Append-only revision history and reviewed alias decisions |
| `tab-policy.v1.json` | Dispositions for the tabs whose names are already public |
| `upstream-bundle.mjs` | Writes an export that the website's register importer accepts |

## Use

The owner downloads the register as `.xlsx`. This module has no credential and makes no request.

```bash
npm run dsi -- intake register /path/outside/git/register.xlsx
```

The command prints counts and reason codes. The full reconciliation stays in the research store. It exits with 1 while any tab needs review.

To review the held tabs, put `tab-overlay.json` in the research store:

```json
{"schema": "dsi.tab-overlay.v1", "exported_by": "NAME", "tabs": {"TAB": {"disposition": "import", "reason": "WHY", "id_column": "ID", "reviewer": "OTHER NAME", "reviewed_at": "2026-01-05T00:00:00Z"}}}
```

The reviewer must not be the exporter. The overlay cannot change a disposition from the public policy.
