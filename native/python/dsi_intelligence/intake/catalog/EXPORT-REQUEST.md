# Export request

What the research system needs before it can hold any real knowledge. The titles and dates are the ones that the public issues already name. The dates are in `required-exports.v1.json`.

**Missing permission, the same for every line:**

1. **Read access.** Read-only access to the DeFi Scoring folder, or a download by its owner. No session has had either, so nobody has compared the 95-tab baseline with the current workbook.
2. **Use rights, separate from access.** For each source, a grant that names `rag`, and `embedding` or training only if they are meant. A document that can be read has no such right by itself. Until then the import keeps it on hold.
3. **A named reviewer** who is not the person that made the export.

| Exact title | Format | Purpose | Issues |
|---|---|---|---|
| DeFi Scoring — Local AI Intelligence Master Register | XLSX, whole workbook with every tab, hidden ones too | Compare the workbook with the 95-tab baseline and give every tab a disposition | #5, #7, #12, #27 |
| DeFi Scoring — START HERE — Coordinator Recovery & Continuation Prompt | DOCX | Programme state and decisions that the catalogue has to match | #5 |
| DeFi Scoring — Local AI Engineering Intelligence — Research Priorities & Capability Roadmap | DOCX | Priorities for research gaps and engineering intelligence | #5, #30 |
| DeFiScoring-Research-Register-R01-R18-2026-12-14.csv | CSV as it is | Status of the questions R01 to R18 | #7, #30 |
| CHATGPT2_W16_Knowledge_Integrity.zip | ZIP as it is | Real archive for intake, and rules for knowledge integrity | #7 |
| 00 Research Scope — R04 Protocol and Asset Admission.md | Markdown file as it is | Which protocols and assets may enter the graph | #19 |
| 00 Research Scope — R05 Data Licences and Intended Uses.md | Markdown file as it is | Which uses each source permits | #8 |
| 00 Research Scope — R07 Privacy, Corrections and Retention.md | Markdown file as it is | Rules for correction, retention and withdrawal | #8 |
| 00 Research Scope — R13 Protocol Control and Upgrade Exposure.md | Markdown file as it is | Control and upgrade relations of protocols | #19 |
| DeFi Scoring — GEMINI04-DFI-20261218 — Wave 05 — Admission Specifications | DOCX | Who may admit knowledge, and on what evidence | #8, #27 |
| DeFi Scoring — GEMINI03-DFI-20261218 — Wave 06 — Implementation Specs | DOCX | Requirements for retrieval and memory | #12, #27 |
| DeFi Scoring — Evidence-Preserving Explanations and AI Evaluation — 2026-12-14 | DOCX | What a cited answer and an abstention must show | #12 |
| DeFi Scoring — Economic Claim Graph and Systemic Contagion — 2026-12-14 | DOCX | Economic dependencies for the graph | #19 |
| DeFi Scoring — Historical Availability and Source Dependence — 2026-12-14 | DOCX | What was known when, and which sources depend on each other | #19 |
| DeFi Scoring — Research Programme and Folder Guide — 2026-12-14 | DOCX | Meaning and state of the folders | #30 |
| DeFi Scoring — Research Programme Extension 2 — R13–R18 — 2026-12-14 | DOCX | Questions R13 to R18, several without a public title | #30 |

**Two topics have no title.** Blockchain infrastructure, and node and RPC research, are a priority of the programme, but no public issue names a document. Please give the exact titles, or say that none exist.

**Seven of the 18 questions have no public title** (see `dsi_intelligence/research/questions.py`). The register R01 to R18 answers that.

**Also needed for a first release (#8):** the exclusion list of the evaluation owner, a signing key that stays outside DSI, and registered reviewers in the authority ledger (#47).

## How to hand it over

Keep the folder outside every checkout. Do not paste links, file IDs or content into an issue.

```bash
uv run dsi-intelligence intake register /path/outside/git/register.xlsx
```

```bash
uv run dsi-intelligence intake inventory /path/outside/git/folder --exported-by NAME
```

The second command lists which of these exports are still missing. The steps after that are in [the intake guide](../README.md).
