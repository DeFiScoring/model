# Offline intake (#7)

Verified export in, immutable candidate passages out. A candidate is not knowledge: only an independent admission and a signed release (#8) make it retrievable.

1. The manifest (`dsi.export-manifest.v1`) and every byte are checked. A missing, extra or changed file refuses the whole export.
2. Each file is parsed in a child process.
3. All results become visible together, when the index is replaced.

Every member ends as `candidate`, `withheld`, `held`, `unsupported`, `corrupt` or `refused`. The counts always add up to the number of members. Only candidates are listed, and only their originals are stored.

| Type | Support |
|---|---|
| Markdown, text, JSON, YAML, source code | Yes |
| CSV, XLSX | Yes. Formulas are kept as text and never evaluated. A workbook tab needs a reviewed disposition |
| DOCX | Yes. Deleted and hidden text is dropped and counted |
| ZIP | Text members only. Nested containers are skipped and counted |
| PDF and everything else | Refused as `unsupported` |

## Citations

Each document has one normalized text. A passage is a character range of it, so `resolveCitation()` can find the text and check it again. A spreadsheet row is cited by tab and range. An archive member is a source of its own, with an ID derived from the archive's ID and the member path. `text_digest` covers the whole normalized text of the document. `passage_digest`, beside the citation, covers the passage.

## Limitations

- The child process cannot write files, start processes or read outside the parser code. Node 22 cannot block its network access. It is containment, not a qualified sandbox, so PDF and third-party parsers wait for #14.
- Original IDs and states come from the source. `verified` in a source is a claim by that source, not an admission.
- Rollback: delete the research store and import again. Nothing outside it changes.
