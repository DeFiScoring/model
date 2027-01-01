# Offline intake (#7)

Verified export in, immutable candidate passages out. A candidate is not knowledge: only an independent admission and a signed release (#8) make it retrievable.

1. The manifest (`dsi.export-manifest.v1`) and every byte are checked. A missing, extra or changed file refuses the whole export.
2. Each file is parsed in a child process.
3. All results become visible together, when the index is replaced.

Every member ends as `candidate`, `withheld`, `held`, `unsupported`, `corrupt` or `refused`. The counts always add up to the number of members. Only candidates are listed, and only their originals are stored.

| Type | Support |
|---|---|
| Markdown, text, JSON, YAML, source code | Yes |
| CSV, XLSX | Yes. Formulas are kept as text and never evaluated. Date cells become ISO dates. Hidden rows and columns are left out and counted |
| DOCX | Yes. Deleted and hidden text is dropped and counted, also when a style hides it. Notes and comments are counted and not read |
| ZIP | Text members only. Nested containers are skipped and counted |
| PDF and everything else | Refused as `unsupported` |

## For an operator

Put each download in its own folder under `DSI_HOME/research/inbox`. All lists below are private files in `DSI_HOME/research`. The commands print counts.

| Step | Command | Result |
|---|---|---|
| 1 | `dsi-intelligence intake discover` | Which folders are new, changed or already imported. It stores nothing but this list |
| 2 | `dsi-intelligence intake inventory DIR --exported-by NAME` | Changes since the last time, and a draft manifest with every file on hold |
| 3 | `dsi-intelligence intake review` | `review-queue.json` with files that need a person, and `review-template.json` to fill in |
| 4 | `dsi-intelligence intake decide REVIEW.json` | Records the decisions for exactly these bytes |
| 5 | `dsi-intelligence intake import DIR --approved` | Imports the approved files |
| 6 | `dsi-intelligence release prepare INPUT.json --at TIME` | What each passage still needs before a release (#8) |
| | `dsi-intelligence intake status`, `dsi-intelligence intake history CANDIDATE` | State of the store, and all versions of one source |

- The reviewer is not the exporter. A changed file closes itself until someone reviews the new bytes, and the old version stays.
- **Opening a file grants no use.** It may then be read by the import. Search, embedding and training each need a grant.
- Evaluation files cannot be opened. A file that one review marked as evaluation material stays closed, whatever a later review says. A file with the same bytes is closed as well, and its passages are marked while the mark stands.
- The decision with the latest date counts. A reviewer who later exports the same file has not reviewed that export.
- The reviewer's name is a claim here. The admission in #8 is what has to be authenticated.

## Rules

- A JSON or JSON lines file has to be valid. Its decoded strings are searched for credentials and instructions too, because an escape can hide both.
- `attribution` in the manifest holds what a source says about its author, publisher, date and licence. It is a claim. It grants no use, and a stated licence does not replace a signed grant (#8).
- The command `intake inventory` drafts a manifest. Every file starts restricted and on hold, so importing the draft stores no text.
- An export that is older than the last one for a source changes nothing for that source. It is counted as `older_export`. When two exports have the same time, only stricter labels count. An export that is dated after its import is refused.
- One revision has one content. Other bytes under the same revision are refused as `revision_content_conflict`. If they come with a stricter label, the old text stops being served as well.
- Several revisions of one source in one export need different `modified_at` dates. Otherwise none of them is imported. The latest one is current, and an older or undated one that turns up in a later export is refused as `older_revision`. If such a revision is marked as evaluation material, the source stops being served.
- A hold or withdrawal blocks descendants. A passage inherits the strictest access class in its known source ancestry. The signed release separately checks the permitted purpose and audience.
- A workbook tab is imported only if a second person approved it in the manifest. The public tab policy can still hold it, and a hidden tab needs `hidden_reviewed`.
- A credential in any part of a file refuses the file, because the original is stored. The search looks into nested archives, up to three levels, but not into other formats such as `.gz`, nor into a damaged archive. All nested archives of a file share a limit of 1,000 archives and 256 MB.
- `lineage` lists every source above a passage. An archive member and a document made from another one both inherit it.

## Citations

Each document has one normalized text. A passage is a range of it, so `resolve_citation()` can find the text and check it again. **`start_char` and `end_char` count UTF-16 units, not Python characters**, because the stored records and the shared contracts do. `jstext.py` has the conversion. A spreadsheet row is cited by tab and range. An archive member is a source of its own, with an ID derived from the archive's ID and the member path. `text_digest` covers the whole normalized text of the document. `passage_digest`, beside the citation, covers the passage.

## The store

`DSI_HOME/research` holds `index.json`, `objects/`, `snapshots/`, `staging/`, `writer.lockdb` and the private lists of the commands. The files are the same, byte for byte, as those of the earlier Node 22 intake, and an existing store continues without a migration.

## Limitations

- The store lock uses SQLite and needs a local file system. Do not copy a store from inside the process that is writing to it.
- The manifest is not signed. The names of exporter and reviewer are claims by whoever wrote it.
- **Linux only.** The parse process depends on the resource limits of Linux: 2 GB of address space, processor time and no file writing. On another system the intake refuses with `parser_isolation_unavailable` and parses nothing.
- The parse process runs without an environment. An audit hook refuses files outside the interpreter and the parser code, writing, child processes and sockets. The hook sees Python code only. This is containment, not a qualified sandbox, so PDF and third-party parsers wait for #14.
- A parse has 60 seconds. A workbook with 900,000 filled cells took 20 seconds here before it was refused as too large. A slower machine can run into the limit with a file that another one reads. The file then counts as `refused` (`parser_timeout`) and is never partly read.
- Original IDs and states come from the source. `verified` in a source is a claim by that source, not an admission.
- Every test uses synthetic files. No real export has been read.
- Rollback: see below. Outside the research store, an import changes only `DSI_HOME/watermarks/research-index.json`.

## Rollback example

`index.json` is the only file that an import changes. Copy it before an import, and put the copy back to undo it:

```bash
cp "$DSI_HOME/research/index.json" "$DSI_HOME/research/index.before.json"
uv run dsi-intelligence intake import DIR --approved
mv "$DSI_HOME/research/index.before.json" "$DSI_HOME/research/index.json"
```

Before the first import there is no `index.json` to copy. To undo that import, move `index.json` away. The same import can run again later. Released knowledge does not change. Use `outdated()` to compare it with the restored store.

The watermark still names the index that was undone. Until the next import, [`restored check`](../recovery/README.md) refuses a backup of this store.
### Catalogue-bound import and downstream use

Use the [catalogue guide](catalog/README.md#drive-folder-observations) for complete folder observations and revision-bound reviews. The intake reader enforces member and bundle limits while reading from disk. Malformed exports fail before the private index is committed. A reviewed register tab holds for a changed formula even when its displayed value stays the same. Row IDs with surrounding whitespace or missing required values are quarantined. Duplicate IDs remain ambiguous.

**Session 08, knowledge releases.** `current_candidate()` supplies the current candidate for admission and `resolve_citation()` checks exact historical bytes. A complete folder observation closes a missing source and its descendants. When a file returns, its withdrawn revisions stay closed. A new source revision needs a fresh review. A changed revision remains unavailable until its exact bytes and parent are imported. Corrections preserve historical citation evidence while the source and lineage remain open.

A catalogue-known source that was withdrawn or has a different revision, digest or parent stays closed to parsing even
when an explicit manifest names it. A derived record with a catalogued source as its parent is eligible only when that
parent's exact catalogue entry is still current and the parent has an eligible candidate. When a new parent revision is
admitted, its earlier derivatives need new evidence. Import metadata keeps reviewer-supplied research families, publication
dates and original IDs as attributed claims.

For a withdrawal, first record the complete observation. Compare the current candidates with the previously admitted records using the release `outdated()` procedure. Apply the signed revocation notice before rebuilding any search index, cache or derived report. Published releases and restored copies use the signed release watermark to enforce the withdrawal. Keep the latest catalogue, review journal and watermarks when restoring intake data. An incomplete observation cannot establish withdrawal.

**Session 09, protocol dossiers.** Intake supplies the opaque source key, immediate parent, original IDs, exact revision and locator, plus normalized text digests. The complete folder ancestry is in the private catalogue. Keep unresolved aliases separate and apply the existing release and dossier gates before using a candidate as evidence.

### Reproduce the synthetic intake measurements

Run from `native/python` with the locked development dependencies. Keep `TMPDIR` outside the checkout.

```sh
uv run --locked python -m tests.intake.bench_catalogue 24
uv run --locked python -m tests.intake.bench_catalogue 48
uv run --locked pytest -q tests/catalog tests/intake tests/knowledge
```

The benchmark times paired capture, an unchanged refresh, byte verification, restricted parsing and exact citation resolution.
It reports private file sizes and process high-water RSS, and checks that one expected citation disappears after withdrawal.
Its rights report deliberately supplies no grants. Eligible release and context coverage therefore require the separate signed
release test. For a real coverage report, use a currently authorized private export and the approved grant and reviewer
records for each research, inference or training purpose.
