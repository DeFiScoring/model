# Workflows

Answers one protocol question from approved research and one exact calculation, and leaves a report that can be checked and repeated. Issue [#218](https://github.com/DeFiScoring/model/issues/218).

**This is for development only.** No model is qualified, only synthetic cohorts are accepted, and a report authorizes nothing.

## Commands

| Command | Purpose |
|---|---|
| `dsi-intelligence workflow run REQUEST.json --cohort FILE --calculator FILE` | Run once and store the report |
| `dsi-intelligence workflow verify ID` | Check every byte of a stored report |
| `dsi-intelligence workflow replay ID --calculator FILE` | Run again with the recorded times and model replies, and compare |

- `--website DIR` or `DSI_WEBSITE_REPO` names the clone. `--knowledge`, `--exclusion`, `--backend` and `--authority` are those of `ask`.
- Without `--backend`, no model runs. The report then has the calculation and says `no_model_available`.
- `--calculator` is the built Rust program `dsi-anomaly`. The request pins its SHA-256.

## Steps

| Step | What it does | Examples of a stop |
|---|---|---|
| `cohort` | Compares the bytes, network, times and age of the records with the request | `cohort_changed`, `cohort_after_as_of`, `cohort_stale`, `cohort_has_answers` |
| `retrieval` | Searches the pinned commit and the signed release | `retrieval_notice_expired`, `exclusion_list_required` |
| `calculation` | Runs the Rust program and checks the digest over all its lines | `calculator_changed`, `calculation_receipt_does_not_match`, `deadline_exceeded` |
| `answer` | Asks one specialist, then the fixed claim rules | `no_model_available`, `inference_policy_denied`, `no_claim_was_supported` |
| `evidence_still_stands` | Reads every citation again after the answer | `evidence_withdrawn` |
| `independent_evaluation` | Never runs here. The report holds the request for it | always `not_run` |

A stop ends the run. The report keeps what happened before and marks the rest as `not_run`. Nothing is filled in.

| Status | Meaning | Exit code |
|---|---|---|
| `answered` | Claims passed the fixed rules. A person still has to read them | 0 |
| `abstained` | The evidence or the model gave no supported claim | 5 |
| `refused` | A rule, a right, the authority or a pinned digest said no | 3 |
| `failed` | A program or source failed or took too long | 6 |
| `cancelled` | The caller stopped it. The programs that it started have ended | 1 |

## The request

```json
{"schema": "dsi.workflow-request.v1", "question": "…", "specialist": "protocol-researcher", "repo": "DeFiScoring/website",
 "revision": "COMMIT", "release": "GENERATION:MANIFEST_SHA256", "as_of": "2026-02-01T00:00:00Z",
 "cohort": {"data": "synthetic", "network": "net.synthetic", "sha256": "…", "max_age_ms": 300000},
 "calculation": {"tool": "dsi-anomaly", "program_sha256": "…"}, "limits": {"calculation_ms": 20000, "answer_ms": 60000}}
```

The cohort is a tape of `dsi-anomaly replay` without `labels`, because labels say what the right answer is. A cohort whose `data` is not `synthetic` is refused: nothing here can check the rights to real records.

## The report

It lies under `receipts/workflows/ID` of the private store. The ID is the SHA-256 of `manifest.json`, which lists the digest of every other file.

| File | Content |
|---|---|
| `request.json`, `cohort.json`, `calculation.ndjson` | The exact input and output |
| `report.json` | Steps, answer, digests, and what qualifies the result |
| `evidence.json` | An `Evidence` contract for each passage. Only the calculation has its text here |
| `receipts.json` | `Receipt` contracts for the calculation, the answer and the whole run. The last stays `incomplete` until somebody evaluates it |
| `evaluation-request.json` | For the evaluator, who must not be an author. `candidate` has the digests of the search settings, the prompt and the tools of the model, and the budget. A part that nothing fixes here has a reason instead of a value, such as the time of freezing |
| `record.json` | The times and the model replies, for `replay` |

`replay` gives the same ID, or says which files differ. The research is read again, so a passage that was withdrawn since then makes a difference.

The ID covers the times of the run. `semantic_digest` in the report covers only what was found: status, gaps, claims, evidence and the calculation. Two runs that find the same have the same one, and it is in the receipt of the run too.

`stand_ins` names the parts that a test replaced, as far as the program can know. It sees the scripted model. It does not see that a local server is not a real model, or that another program is behind the pinned digest of the calculator.

## Borders

- **Rust calculates.** Python copies words and figures from the output into a passage. It groups equal neighbours and has no formula.
- **The model gets no tools.** It cannot start the calculation or change its input.
- **Go does not run this.** The index of the Go program is read as before. A run that needs a lease or a retry belongs to its task engine.
- **The typed tools of [#214](https://github.com/DeFiScoring/model/issues/214)** can replace `AnomalyReplay` in `calculation.py`. A calculator has `tool` and `calculate()`, and the rest does not change.

## Limits

- The calculation runs without environment and input and has a deadline. It does not run in the jail of `dsi-isolation`.
- `verify` finds changed bytes. It does not show who wrote the report, because nothing signs it.
- A stored report keeps the quotes of its claims, also when the passage is withdrawn later. `replay` shows that, and `verify` does not.
- The program file is compared before and after the run. Whoever can replace it twice in between is not stopped.

## Tests

`uv run pytest tests/workflows`. The model is always a stand-in. `DSI_ANOMALY_BIN` and `DSI_AUTHORITY_BIN` name the built Rust programs, and `DSI_ENGINEERING_BIN` the Go program. Without them these cases are skipped, and a skipped test is not a pass.
