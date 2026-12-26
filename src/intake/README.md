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
| 1 | `dsi intake discover` | Which folders are new, changed or already imported. It stores nothing but this list |
| 2 | `dsi intake inventory DIR --exported-by NAME` | Changes since the last time, and a draft manifest with every file on hold |
| 3 | `dsi intake review` | `review-queue.json` with files that need a person, and `review-template.json` to fill in |
| 4 | `dsi intake decide REVIEW.json` | Records the decisions for exactly these bytes |
| 5 | `dsi intake import DIR --approved` | Imports the approved files |
| 6 | `dsi release prepare INPUT.json --at TIME` | What each passage still needs before a release (#8) |
| | `dsi intake status`, `dsi intake history CANDIDATE` | State of the store, and all versions of one source |

- The reviewer is not the exporter. A changed file closes itself until someone reviews the new bytes, and the old version stays.
- **Opening a file grants no use.** It may then be read by the import. Search, embedding and training each need a grant.
- Evaluation files cannot be opened. A file that one review marked as evaluation material stays closed, whatever a later review says.
- The decision with the latest date counts. A reviewer who later exports the same file has not reviewed that export.
- The reviewer's name is a claim here. The admission in #8 is what has to be authenticated.

## Rules

- A JSON or JSON lines file has to be valid. Its decoded strings are searched for credentials and instructions too, because an escape can hide both.
- `attribution` in the manifest holds what a source says about its author, publisher, date and licence. It is a claim. It grants no use, and a stated licence does not replace a signed grant (#8).
- The command `intake inventory` drafts a manifest. Every file starts restricted and on hold, so importing the draft stores no text.

- An export that is older than the last one for a source changes nothing for that source. It is counted as `older_export`. When two exports have the same time, only stricter labels count. An export that is dated after its import is refused.
- One revision has one content. Other bytes under the same revision are refused as `revision_content_conflict`. If they come with a stricter label, the old text stops being served as well.
- Several revisions of one source in one export need different `modified_at` dates. Otherwise none of them is imported. The latest one is current, and an older or undated one that turns up in a later export is refused as `older_revision`. If such a revision is marked as evaluation material, the source stops being served.
- What was made from a withheld source is withheld with it. A parent that is only held, or that has a stricter access class, does not change its children.
- A workbook tab is imported only if a second person approved it in the manifest. The public tab policy can still hold it, and a hidden tab needs `hidden_reviewed`.
- A credential in any part of a file refuses the file, because the original is stored. The search looks into nested archives, up to three levels, but not into other formats such as `.gz`, nor into a damaged archive. All nested archives of a file share a limit of 1,000 archives and 256 MB.
- `lineage` lists every source above a passage. An archive member and a document made from another one both inherit it.

## Citations

Each document has one normalized text. A passage is a character range of it, so `resolveCitation()` can find the text and check it again. A spreadsheet row is cited by tab and range. An archive member is a source of its own, with an ID derived from the archive's ID and the member path. `text_digest` covers the whole normalized text of the document. `passage_digest`, beside the citation, covers the passage.

## Limitations

- The store lock uses the SQLite module of Node 22. Node calls that module experimental and prints a warning. It needs Node 22.13 or later and a local file system. Do not copy a store from inside the process that is writing to it.
- The manifest is not signed. The names of exporter and reviewer are claims by whoever wrote it.
- The child process cannot write files, start processes or read outside the parser code. Node 22 cannot block its network access. It is containment, not a qualified sandbox, so PDF and third-party parsers wait for #14.
- Original IDs and states come from the source. `verified` in a source is a claim by that source, not an admission.
- Rollback: see below. Nothing outside the research store changes.

## Rollback example

`index.json` is the only file that an import changes. Copy it before an import, and put the copy back to undo it:

```bash
cp "$DSI_HOME/research/index.json" "$DSI_HOME/research/index.before.json"
npm run dsi -- intake import DIR --approved
mv "$DSI_HOME/research/index.before.json" "$DSI_HOME/research/index.json"
```

Before the first import there is no `index.json` to copy. To undo that import, move `index.json` away. The same import can run again later. Released knowledge does not change. Use `outdated()` to compare it with the restored store.
