# Readiness

`dsi-intelligence readiness` says what blocks each specialist next, and why ([#235](https://github.com/DeFiScoring/model/issues/235)). Live reports inspect local sources. The report runs no inference and grants no authority.

**No real model has passed any gate.** On a clean machine the report is empty, or it says that the model is missing. The examples in `tests/readiness/fixtures` are invented, also where they say `synthetic: false`.

## Commands

| Command | Result |
|---|---|
| `dsi-intelligence readiness report FILE…` | The report as JSON. `--at TIME` fixes the time, `--max-age-days N` the age of a trial that still counts (90) |
| `dsi-intelligence readiness report FILE… --text` | The same for people |
| `dsi-intelligence readiness report FILE… --historical` | Replay a prior v1 snapshot. The report identifies the replay as historical |
| `dsi-intelligence readiness report FILE… --sources SOURCES.json` | Recheck the local registry, installed files and corpus release against the current clock |
| `dsi-intelligence readiness compare OLD.json NEW.json` | Changed gates, and numbers of equal groups |

An offline report produces the same bytes for the same files and time. Exit code 0 means the command produced a report. See each row's state for the result.

The sources file supplies operator-selected paths. Keep it, the registry and release trust roots under operator control, outside the checkout.

```json
{
  "registry": {"catalogue": "catalogue.json", "places": "model-places.json"},
  "corpora": ["evaluation-dataset-request.json"]
}
```

Each corpus request uses the input to `datasets summary`. The report checks the named manifest against the signed release, current withdrawal notice, watermark and exclusion list. The registry checks installed files and current decision standing through the same authority options as `models status` (`--program`, `--state`, `--anchor`, `--policy`, `--tools`). Supply the scope and released aggregate receipts as positional files. Live mode rejects saved registry and corpus summaries and uses the process clock. Add `--rehearsal` for explicitly simulated corpus decisions.

## Summaries

| Schema | From | Says |
|---|---|---|
| `dsi.readiness-scope.v1` | The operator | Which specialists should exist, with model, tasks and corpus. Without it the report lists the registered models, and cannot miss one |
| `dsi.model-status.v1` | `dsi-intelligence models status --verify` with the places of the authority | Identity, files, admission and signed qualifications |
| `dsi.corpus-summary.v2` | `datasets summary` | Manifest digest, signed release and notice identities, exclusions, rights expiry and aggregate source provenance |
| `dsi.corpus-summary.v1` | The owner of the corpus | Historical digest, size, end of rights and withdrawal |
| `dsi.trial-receipt.v1` | `dsi-intelligence trial run` | Latency, memory and structured answers on this machine |
| `dsi.portfolio-receipt/1` | The evaluator, as a released aggregate | Results on fresh cases |

The forms are closed ([inputs.v1.json](inputs.v1.json)). A file with an unknown field, another version, an impossible date or a broken seal is counted under `inputs.refused` with a reason and is not used. The report never shows its name or content. The same run twice counts once. Two different answers to one question stop the report.

## Gates

`model` → `files` → `admission` → `corpus` → `trial` → `evaluation` → `review`. A gate that does not pass has one state, one reason, one issue and one next step. `next` is the first of them.

| State of a specialist | Meaning |
|---|---|
| `unavailable` | No model with this name is registered |
| `blocked` | A gate before the end of the trial is not passed |
| `synthetic_only` | The only runs used a stand-in or invented data |
| `trial_complete` | Files, admission and a real trial are fine. The rest is open |
| `independently_reviewed` | Every gate passed, and each requested task has a current signed qualification covering its required evaluation capabilities |
| `expired`, `revoked` | Something that was valid has ended or was withdrawn. This wins over every other state |

- A trial cannot qualify itself. The review needs a signature of a person that names an evaluation receipt of this report.
- An evaluation counts only for the same profile, parts and corpus, with a verified identity, a scan without overlap, the verdict `go` and nothing open.
- `null` is unknown. A cost without accepted cases is unknown, not zero. A rate without cases or with unobserved cases is unknown.
- Trial and evaluator numbers are reported observations. Synthetic costs stay unknown. A submitted receipt alone cannot establish verified backend performance.
- Saved registry and corpus summaries are diagnostic. Only a live report verifies the installed files and release standing. A v2 rehearsal counts as synthetic. Use historical mode to inspect an earlier v1 gate result.

## Comparison

Numbers are compared only when the profile, build, budget and the cases are equal, and for a trial also the machine. When a v2 summary is present, evaluation comparisons also require the same rights inputs, release, notice and exclusions. Otherwise `differs` names the differences and leaves the numbers out.

## Limits

- A seal establishes content consistency. The live path checks source standing at report time. Keep prior snapshots for audit and recheck current standing before each use.
- Real corpus readiness requires authenticated dataset-use authority for the evaluation purpose. Until it is wired to this consumer, live reporting returns the specific release refusal or `authentication_required` for a current release.
- Trial receipts carry reported resource numbers. Missing measurements block the trial gate, and present numbers require independently verified process and resource evidence before the gate can pass.
- Qualification requires independent evaluation and a current signed decision naming the exact receipt and specialist task.

## When something fails

`usage: input_unreadable` or `two_status_summaries`: check the list of files. A summary under `refused` with `wrong_form` comes from another version: make it again with the program of this version. Remove the module folder to go back. Nothing else depends on it, and it stores nothing.

## Exact task coverage

Use the task IDs in the [qualification map](../model_registry/qualification-map.v1.json). A generic routing kind cannot establish eligibility. The current ceiling is public input and low risk. A task whose mapped capability is unavailable stays blocked.

| Specialist | Task | Required evaluation capabilities |
|---|---|---|
| `protocol-intelligence` | `protocol_intelligence` | `protocol-intelligence` |
| `cross-chain-reasoning` | `cross_chain_reasoning` | `blockchain-intelligence`, `protocol-intelligence` |
| `contract-assurance` | `contract_assurance` | `security-research`, `deterministic-tools` |
| `oracle-integrity` | `oracle_integrity` | `blockchain-intelligence`, `security-research` |
| `risk-explanation` | `risk_explanation` | `financial-reasoning`, `deterministic-tools` |
| `liquidity-liquidation` | `liquidity_liquidation` | `financial-reasoning`, `deterministic-tools` |
| `systemic-stress` | `systemic_stress` | `financial-reasoning`, `research-forecasting` |
| `anomaly-incident` | `anomaly_incident` | `blockchain-intelligence`, `security-research` |
| `scenario-forecasting` | `scenario_forecasting` | `financial-reasoning`, `research-forecasting` |
| `research-synthesis` | `research_synthesis` | `protocol-intelligence`, `retrieval` |

A newer comparable stop or defer supersedes the older positive receipt. The report keeps the newer verdict visible and requires fresh review. A withdrawn corpus or model is shown as revoked. Historical receipts remain available for review. The reader uses aggregate summaries only.

From `native/python`, run `uv run --no-sync pytest tests/model_registry tests/readiness tests/workflows tests/inference/trials`. Set `DSI_AUTHORITY_BIN` to the built #286 authority for the signed round trip and supervised trial. The trial uses a scripted server and ephemeral principals. `PYTHONPATH=tests uv run --no-sync python tests/readiness/measure.py 100 1000` measures invented receipts with duplicate, missing and conflicting evidence.
