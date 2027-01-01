# Operating approved local models

From a file on the disk to a specialist in use, and back. Refs [#210](https://github.com/DeFiScoring/model/issues/210), [#211](https://github.com/DeFiScoring/model/issues/211), [#235](https://github.com/DeFiScoring/model/issues/235).

## What exists today

| Level | What is there |
|---|---|
| Implemented | Adapters for `llama-server`, `mlx_lm.server` and vLLM, registry, plan, trial, readiness report |
| Tested only with a stand-in | Every start, load, cancellation and memory limit. The stand-in is a small program that answers like a server and holds no model |
| Tried with a real model | **None** |
| Evaluated by the evaluator | **None** |
| Qualified | **None** |

A passed test proves an adapter or a rule. It says nothing about a model. Do not call a model evaluated because a stand-in or an invented receipt passed.

The authority must explicitly enable `model_admit` and `model_qualify`. Its current trust configuration supports test identities only. The test fixtures exercise the approval flow without granting permission to run a real model.

## Steps

Keep the catalogue, the places file and all receipts outside Git, in a folder that only you can write. No step downloads anything.

1. **Find.** Copy the files into a plain folder first when they come from a cache with links.

   ```bash
   dsi-intelligence models discover DIR
   ```

2. **Describe and check the source.** The program fills in what the file says. You fill in the rest from the publisher: revision, licence and its uses, tokenizer. Leave `null` when you do not know. `null` stops the model, and a guess would hide that.

   ```bash
   dsi-intelligence models describe gguf DIR FILE
   ```

3. **Plan.** Copy `serving` into the profile, with `cache_bytes_per_token` as `own_bytes_per_token`. Then look at every reason that is left.

   ```bash
   dsi-intelligence models plan DIR FILE --parallel 2
   dsi-intelligence models status --catalogue CATALOGUE --places PLACES --verify
   ```

4. **Admit.** A person who did not write the documents signs an admission with purpose `local_trial`. It permits local trials of the exact profile until the approval or statement expires.

   ```bash
   dsi-intelligence models request admission INPUT
   dsi-intelligence models apply admission INPUT --envelope ENVELOPE --program P --state S --anchor A --policy L --tools T
   ```

5. **Try.** `check` starts nothing and names every reason against a start. Run it first.

   ```bash
   dsi-intelligence trial check ID --catalogue CATALOGUE --places PLACES --authority SESSION --memory-bytes N
   dsi-intelligence trial run ID --catalogue CATALOGUE --places PLACES --authority SESSION --memory-bytes N --out RECEIPT
   ```

6. **Evaluate.** The evaluator runs fresh cases that nobody here has seen, and releases a receipt of totals. This program cannot start it or read its cases.
7. **Qualify.** Prepare a `dsi.model-qualification.v2` statement using purpose `specialist_qualification`. Set `task_kind` to an exact task from [the qualification map](qualification-map.v1.json). Use the `qualification_mapping` digest from model status as `binding.mapping`. Copy the evaluator candidate and part digests into the binding, together with the specialist reference and model kind. Include each required `dsi.portfolio-receipt/2` in `receipts` and its full canonical document digest in `statement.evidence`. This binds the task, evaluator version, criteria, verdict, exact model parts and evidence lineage. The signed scope and context must fit the mapping and evaluation. A reviewer who took no part in building or evaluating the profile signs the request.

   ```bash
   dsi-intelligence models request qualification INPUT --catalogue CATALOGUE
   dsi-intelligence models apply qualification INPUT --catalogue CATALOGUE --envelope ENVELOPE --program P --state S --anchor A --policy L --tools T
   ```

   Retain the statement, request and receipts together in the catalogue qualification record. Add further aggregate evaluations to the catalogue’s `evaluations` array so current status can reflect a newer stop or defer under the same task and criteria. Request preparation and apply both check for withdrawn and superseded evidence. Apply uses the live clock. Keep older statements and v1 aggregate receipts for history. Qualification requires a fresh task-bound evaluation and a signed review.

### Specialist evaluation coverage

The mapping pins exact specialist profiles and a public, low-risk scope. All profiles here require owner-accepted criteria, current evidence and independent review. The listed capability families refer to the current evaluator interfaces.

| Specialist task | Required capabilities | Additional evidence needed |
|---|---|---|
| `protocol_intelligence` | Protocol intelligence | |
| `cross_chain_reasoning` | Blockchain intelligence and protocol intelligence | |
| `contract_assurance` | Security research and deterministic tools | Task-bound engine evidence |
| `oracle_integrity` | Blockchain intelligence and security research | |
| `risk_explanation` | Financial reasoning and deterministic tools | Task-bound engine evidence |
| `liquidity_liquidation` | Financial reasoning and deterministic tools | Task-bound engine evidence |
| `systemic_stress` | Financial reasoning and research forecasting | Task-bound forecast evidence |
| `anomaly_incident` | Blockchain intelligence and security research | |
| `scenario_forecasting` | Financial reasoning and research forecasting | Task-bound forecast evidence |
| `research_synthesis` | Protocol intelligence and retrieval | |

The existing portfolio observations command issues model receipts. The engine and forecast evaluators need a reviewed receipt interface for the listed multi-capability tasks. The retrieval tasks `retrieval_embed`, `retrieval_rerank` and `retrieval_entail` also need independently issued exact registry-profile lineage. The adaptation rehearsal's historical qualification statement can still be inspected in the catalogue. It cannot provide an admission or qualification. The integrated trial can use the typed availability and failure results from `trial check` and `trial run`.
8. **Look.** Make a report regularly and after every change. It names the first blocked step of each specialist.

   ```bash
   dsi-intelligence readiness report SCOPE STATUS CORPUS RECEIPT --text
   dsi-intelligence readiness compare OLD NEW
   ```

## When a model has to stop

| Case | Do |
|---|---|
| At once, everything | `dsi-intelligence inference stop`. Running requests end, and no new one starts |
| One model for good | Add its digest to `withdrawn` in the catalogue and raise `version`. This needs no signature. Pass the new number as `--min-version`, so an old copy cannot bring it back |
| A file changed | `models verify` names the difference. Do not change the manifest to fit. Find out who changed the file |
| The server uses more memory than reserved | It is stopped. Measure again with a smaller context or fewer slots |
| An approval or a receipt has expired | The model is refused by itself. Repeat the step. Never move the date by hand |

`inference enable` starts again after a stop. First find out why somebody stopped it.

## Limits of time and memory

| Limit | Where |
|---|---|
| One request, including its wait in the queue | `timeout_ms`, in a trial `--request-ms` |
| The start of a server, and a whole trial | `--startup-ms`, `--total-ms` |
| Memory of all servers | `--memory-bytes`. A server that does not fit is not started. An idle one is ended for it |
| Context | A longer input is refused. Nothing is cut off |

After a cancelled request the memory stays reserved until the server is done with it.

## The same result again

The profile names weights, adapter, program, prompt and settings by digest, and the receipt repeats them. Keep both. A changed setting is a new profile, which needs its own admission, trial and evaluation. The same profile on another machine keeps its identity, but its latency and memory have to be measured again.

## Go back

Put the old catalogue content into a file with a higher `version`. Its admissions still count if they have not ended and nobody withdrew them. The files of an old model are never deleted by these programs.
