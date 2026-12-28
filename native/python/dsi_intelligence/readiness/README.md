# Readiness

`dsi-intelligence readiness` says what blocks each specialist next, and why ([#235](https://github.com/DeFiScoring/model/issues/235)). It reads finished summaries. It runs no model, opens no store and no network, writes nothing, and cannot approve, promote or deploy.

**No real model has passed any gate.** On a clean machine the report is empty, or it says that the model is missing. The examples in `tests/readiness/fixtures` are invented, also where they say `synthetic: false`.

## Commands

| Command | Result |
|---|---|
| `dsi-intelligence readiness report FILE…` | The report as JSON. `--at TIME` fixes the time, `--max-age-days N` the age of a trial that still counts (90) |
| `dsi-intelligence readiness report FILE… --text` | The same for people |
| `dsi-intelligence readiness compare OLD.json NEW.json` | Changed gates, and numbers of equal groups |

The same files and the same time give the same bytes, in any order of the files. Exit code 0 means that a report was made, not that something is ready.

## Summaries

| Schema | From | Says |
|---|---|---|
| `dsi.readiness-scope.v1` | The operator | Which specialists should exist, with model, tasks and corpus. Without it the report lists the registered models, and cannot miss one |
| `dsi.model-status.v1` | `dsi-intelligence models status --verify` with the places of the authority | Identity, files, admission and signed qualifications |
| `dsi.corpus-summary.v1` | The owner of the corpus | Digest, size, end of rights, withdrawal |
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
| `independently_reviewed` | Every gate passed, and a signed qualification names the evaluation receipt |
| `expired`, `revoked` | Something that was valid has ended or was withdrawn. This wins over every other state |

- A trial cannot qualify itself. The review needs a signature of a person that names an evaluation receipt of this report.
- An evaluation counts only for the same profile, parts and corpus, with a verified identity, a scan without overlap, the verdict `go` and nothing open.
- `null` is unknown. A cost without accepted cases is unknown, not zero. A rate without cases or with unobserved cases is unknown.

## Comparison

Numbers are compared only when the profile, build, budget and the cases are equal, and for a trial also the machine. Otherwise `differs` names what is not equal and no number is given.

## Limits

- The report trusts its input files. A seal shows a change, not who wrote the file. Keep the summaries where only their owners can write. The signatures are checked by `models status`, not here.
- The status can be older than the report. An end is checked again with the time of the report. A withdrawal is seen only with a new status, whose age is in `registry.age_days`.
- The evaluator cannot say yet who repeated its run, so the review is the signed qualification.
- `intake` and `datasets` do not write a corpus summary yet. The operator writes it.

## When something fails

`usage: input_unreadable` or `two_status_summaries`: check the list of files. A summary under `refused` with `wrong_form` comes from another version: make it again with the program of this version. Remove the module folder to go back. Nothing else depends on it, and it stores nothing.
