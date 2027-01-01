# First specialist commissioning

Start with `protocol_intelligence` for public, low-risk research. Use a single local chat candidate with the existing protocol-intelligence profile. Retain the same evidence, context, deadlines and requested outputs for the deterministic or retrieval control and the candidate. Keep coding and financial reasoning as separate evaluations. Deterministic tools retain authority for every financial value.

The installed model decision consumer classifies successful authority operations as `test_authority_only`. The current state for a real candidate is **blocked**. Commissioning needs an independently reviewed operational authority integration and an owner-signed admission for the exact installed profile. It also needs an approved local artifact, eligible data and evaluator custody. An artifact search in the workspace and installed program paths found no candidate weights or supported model server for this rehearsal.

## Candidate selection

The publisher licenses below generally permit commercial use subject to their terms. Review the license and notices of the exact source revision and any conversion or quantization before admission. This comparison checks publisher documentation. The model repositories and quantized artifacts still need independent provenance verification.

| Role and candidate | Published capability evidence | Published context | License | Initial CPU-memory screen |
| --- | --- | --- | --- | --- |
| Protocol specialist and general reasoning · Qwen3-4B-Instruct-2507 | Qwen reports improvements in instruction following, reasoning and long-context understanding across the updated family. Test citation exactness and abstention on protocol discrepancies. | Publisher family advertises up to 256K native tokens. Verify the exact 4B artifact header and runtime limit. Start at 4,096 tokens. | Apache-2.0 according to Qwen’s release documentation. | About 2.3 GiB for packed weights at an assumed effective five bits per parameter. Screen one slot with a 6 GiB planning allowance for the process. |
| Coding control candidate · IBM Granite 8B Code Instruct 4K | IBM reports HumanEvalPack and MBPP-family evaluations for Granite Code. Test pinned-tree comprehension and minimal repair proposals separately. | 4K is the publisher's named variant. Verify the exact installed limit. Start at 4,096 tokens with output reserved. | Apache-2.0 according to IBM’s Granite Code release. | About 4.7 GiB for packed weights. Screen one slot with an 8 GiB planning allowance. |
| Reasoning comparison candidate · DeepSeek-R1-Distill-Qwen-7B | Publisher reports 92.8% MATH-500 pass@1 and 37.6% LiveCodeBench pass@1 for this distillate. Measure unsupported claims, abstention and the cost of longer reasoning output under the same budget. | Publisher caps generation at 32,768 tokens in its evaluation. Obtain the exact configuration for total context. Start at 4,096 tokens. | MIT for the downstream release. Retain applicable Apache-2.0 notices for the Qwen-derived base. | About 4.1 GiB for packed weights. Screen one slot with an 8 GiB planning allowance. |

The weight screen uses `parameter count × 5 ÷ 8 ÷ 2^30`. These are estimates for planning. Replace them with actual shard sizes, the registry’s KV-cache estimate, and then measured process and hardware memory. Reserve output inside the context limit. Keep the first rehearsal at one slot. Increase context or concurrency only after measuring resident memory and tail latency. The checked Cloud environment had a four-CPU quota and a 32 GiB memory ceiling. An accelerator and sufficient installation disk space were unavailable for this rehearsal.

Measure accepted tasks per second, first-token latency, p95 completion latency, peak RSS, cancellation, and input and output tokens. Use independently accepted tasks as the cost denominator. Cost remains unknown until there is an approved monetary rate and observed usage. If energy is available, retain the metered unit separately and use an approved tariff. The cited publisher results use different tasks and settings. The local evaluator must establish an equivalent comparison.

Publisher references are pinned to documentation revisions. [Qwen3](https://github.com/QwenLM/Qwen3/blob/7a2f61ffc7a20d47efcd2bf97f6f2bf52729042e/README.md) · [IBM Granite Code](https://github.com/ibm-granite/granite-code-models/blob/4eaac8e5139fd3a14bbd711321fbb514c92d207b/README.md) · [DeepSeek-R1](https://github.com/deepseek-ai/DeepSeek-R1/blob/0cf78561f1d51c84a21b2190626b21116d5c68bb/README.md)

## Operator procedure

Work in an owner-controlled directory outside Git. Supply physical paths for the artifact, runtime and control files. Retain the publisher revision, license and notices, conversion provenance, tokenizer identity, chat template and quantization alongside the exact file digests. The registry hashes each declared model and runtime file and checks the metadata in GGUF. Record shared runtime dependencies in the separately reviewed installed environment. The process must report its pinned build, loaded file, template, context and slot count before a verified trial can send prompts. Use a single GGUF for the first trial. The trial path leaves split GGUF and vLLM blocked. MLX-LM lacks the serving identity fields for a verified trial. [Registry and runtime details](OPERATING.md) · [Trial configuration](../inference/trials/README.md)

Prepare the registry view and the narrow signed request with the installed command. The reviewer must be independent of the named authors. Use the existing Rust authority with its surviving state and anchor. The owner must approve the artifacts and trust configuration before a real run.

```sh
set -eu
dsi-intelligence models describe gguf "$MODEL_ROOT" "$GGUF" > "$EVIDENCE/weights-description.json"
dsi-intelligence models plan "$MODEL_ROOT" "$GGUF" \
  --parallel 1 --max-context 4096 --memory-bytes "$MEMORY_BUDGET" > "$EVIDENCE/memory-plan.json"
dsi-intelligence models verify "$PROFILE_DIGEST" --catalogue "$CATALOGUE" \
  --places "$PLACES" --min-version "$CATALOGUE_FLOOR" > "$EVIDENCE/verification.json"
dsi-intelligence models request admission "$ADMISSION_INPUT" > "$EVIDENCE/admission-request.json"
```

With owner authorization, apply the independently signed envelope through the existing `models apply admission` procedure. The signed `local_trial` request covers the exact profile digest and expires. Record the statement and request in the catalogue. Once current authority is operational, run the preflight below. It must exit successfully and report `ready: true` before an authorized trial. Supply the reviewed prompt through `--prompt` when the profile pins one. Retain the returned receipt and cleanup status.

```sh
set -eu
dsi-intelligence trial check "$PROFILE_DIGEST" --catalogue "$CATALOGUE" --places "$PLACES" \
  --authority "$SESSION" --min-version "$CATALOGUE_FLOOR" --memory-bytes "$MEMORY_BUDGET" > "$EVIDENCE/trial-check.json"
dsi-intelligence trial run "$PROFILE_DIGEST" --catalogue "$CATALOGUE" --places "$PLACES" \
  --authority "$SESSION" --min-version "$CATALOGUE_FLOOR" --memory-bytes "$MEMORY_BUDGET" --out "$EVIDENCE/trial-receipt.json"
```

The evaluator custodian freezes the candidate, control, accepted criteria, corpus partition and contamination scan. Include representative protocol-version and deployment cases, stale or conflicting evidence, supported citation coverage and abstention. Keep the held-out answers in the evaluator’s custody. Use the evaluator's receipt verifier on the stored plan, comparison arm, criteria, scan, proof and verdict. Release the aggregate `dsi.portfolio-receipt/2` and its full canonical document digest. Prepare the separate `models request qualification` statement with `protocol_intelligence`, the pinned capability mapping, the exact candidate and part digests, the evaluator receipt and its validity window. Only another authorized review may sign the qualification. Run `models status --verify` with current authority after any decision. [Independent evaluator](../../eval/README.md) · [Qualification mapping](qualification-map.v1.json)

For withdrawal or rollback, stop inference, consult the current authority and carry forward every current withdrawal. Keep the authority ledger and its anchor, preserve the receipts, and rebuild the catalogue at a higher version with the previous verified profile only if its current standing and rights still allow it. Advance the operator’s catalogue floor before restarting and rerun the identity, task and authority checks. A stale catalogue cannot be used below that floor. A positive trial receipt alone grants no qualification.
