# Workflows

Answers one protocol question from approved research and one exact calculation, and leaves a report that can be checked and repeated. Issue [#218](https://github.com/DeFiScoring/model/issues/218).

**This is for development only.** No model is qualified, the public command accepts synthetic cohorts, and a report authorizes nothing.

## Commands

| Command | Purpose |
|---|---|
| `dsi-intelligence workflow run REQUEST.json --cohort FILE --calculator FILE` | Run once and store the report |
| `dsi-intelligence workflow verify ID` | Check every byte of a stored report |
| `dsi-intelligence workflow replay ID --calculator FILE` | Run again with the recorded times and model replies, and compare |

- `--website DIR` or `DSI_WEBSITE_REPO` names the clone. `--knowledge`, `--exclusion`, `--backend` and `--authority` are those of `ask`.
- Without `--backend`, no model runs. The report then has the calculation and says `no_model_available`.
- `--calculator` is the built Rust program `dsi-anomaly`. The request pins its SHA-256.
- `--domain-tools` takes its place for a request of version 2. See [Specialist profiles](#specialist-profiles).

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

It lies under `receipts/workflows/ID` of the private store. The ID is the SHA-256 of the canonical `manifest.json`, which lists the digest of every other file. Status verification checks the member names, sizes and digests before showing the report. It streams the unrequested payloads in bounded blocks.

| File | Content |
|---|---|
| `request.json`, `cohort.json`, `calculation.ndjson` | The exact input and output |
| `report.json` | Steps, answer, digests, and what qualifies the result |
| `evidence.json` | An `Evidence` contract for each passage. Only the calculation has its text here |
| `receipts.json` | `Receipt` contracts for the calculation, the answer and the whole run. The last stays `incomplete` until somebody evaluates it |
| `evaluation-request.json` | For the evaluator, who must not be an author. `candidate` has the digests of the search settings, the prompt and the tools of the model, and the budget. A part that nothing fixes here has a reason instead of a value, such as the time of freezing |
| `record.json` | The times and the model replies, for `replay` |
| `specialist.json` | Only for version 2: the whole answer of the specialist profile |

`replay` gives the same ID, or says which files differ. The research is read again, so a passage that was withdrawn since then makes a difference.

The ID covers the times of the run. `semantic_digest` in the report covers only what was found: status, gaps, claims, evidence and the calculation. Two runs that find the same have the same one, and it is in the receipt of the run too.

`stand_ins` names the parts that a test replaced, as far as the program can know. It sees the scripted model. It does not see that a local server is not a real model, or that another program is behind the pinned digest of the calculator.

## Specialist profiles

A request of version 2 asks one of the [specialist profiles](../specialists/profiles/README.md) and uses the calculations of [`dsi-domain-tools`](../../../rust/crates/dsi-domain-tools/README.md). The steps, statuses and files are the same.

```json
{"schema": "dsi.workflow-request.v2", "question": "…", "specialist": "liquidity-liquidation", "family": "depth-under-stress",
 "subject": {"protocol": "Heron", "version": null, "chain_ids": ["eip155:1"], "deployment": null},
 "repo": "DeFiScoring/website", "revision": "COMMIT", "release": "GENERATION:MANIFEST_SHA256", "as_of": "2026-02-01T00:00:00Z",
 "input": {"data": "synthetic", "sha256": "…", "max_age_seconds": 3600},
 "calculation": {"tool": "domain-tools", "program_sha256": "…"}, "limits": {"calculation_ms": 20000, "answer_ms": 60000}}
```

`--cohort` names the input file, which is stored as `cohort.json`:

```json
{"schema": "dsi.workflow-input.v1",
 "calls": [{"method": "liquidity.constant_product", "chain_id": null, "numeraire": null,
   "inputs": {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"},
   "evidence": [{"id": "synthetic.pool", "digest": "…", "basis": "assumed", "chain_id": "eip155:1", "block": null, "finality": null,
     "observed_at": "2026-01-31T23:59:00Z", "known_at": "2026-01-31T23:59:00Z"}]}],
 "about": {"SOURCE_ID": {"protocol": "Heron", "version": null, "chain_id": "eip155:1", "deployment": null,
   "observed_at": "…", "known_at": "…", "finality": null, "upstream_group": "runbook"}}}
```

- `--domain-tools FILE` is the private file of the operator with the paths, the pinned programs and one session. The session needs the role of the profile. Rust asks the authority for every calculation.
- 1 to 16 calls. The caller chooses them, and the model never does. A method that the family does not have is refused before anything is calculated.
- `about` says what is known of a passage. A passage whose source is not named there is left out when the family needs its protocol or chain. The report lists it with the reason. A path of the code is named `REPO/PATH`.
- Only public passages are used in this form. Internal ones are left out as `rights_exceeded`.
- A partial result has to be called one in each claim, an assumption makes a scenario, and `escalation` says why a person has to look.
- The platform contract has no form for these reports yet and gives `not_available`.

Synthetic fixtures may set `about`, `basis` and observations directly. The [historical operator path](HISTORICAL.md) requires verified chain evidence and live dataset permissions. [Registered local candidates](REGISTERED.md) use the signed model registry and worker authority for their public specialist calls.

## Borders

- **Rust calculates.** Python copies words and figures from the output into a passage. It groups equal neighbours and has no formula.
- **The model gets no tools.** It cannot start the calculation or change its input.
- **Go does not run this.** The index of the Go program is read as before. A run that needs a lease or a retry belongs to its task engine.

## Limits

- The calculation runs without environment and input and has a deadline. It does not run in the jail of `dsi-isolation`.
- After a stop, a running call of `dsi-domain-tools` ends by its own deadline, `calculation_ms` at the latest. Its result is dropped, and no further call starts.
- `verify` finds changed bytes. It does not show who wrote the report, because nothing signs it.
- A stored report keeps the quotes of its claims, also when the passage is withdrawn later. `replay` shows that, and `verify` does not.
- The program file is compared before and after the run. Whoever can replace it twice in between is not stopped.

## Tests

`uv run pytest tests/workflows`. The model is always a stand-in. `DSI_ANOMALY_BIN`, `DSI_AUTHORITY_BIN` and `DSI_DOMAIN_TOOLS_BIN` name the built Rust programs, and `DSI_ENGINEERING_BIN` the Go program. Without them these cases are skipped, and a skipped test is not a pass.
