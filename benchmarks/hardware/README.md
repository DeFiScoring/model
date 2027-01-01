# Model and hardware qualification (#6)

**No candidate has been run. No candidate is qualified.** Revisions, file sizes, digests, licence tags and configurations come from the publishers' repositories on Hugging Face, read on 2026-12-24. On 2026-12-26 every pinned revision, file digest and licence tag still matched, and no repository is gated. No weight file was downloaded. Host figures still come from secondary sources, because vendor pages were unreachable. Nobody has reviewed the licences, so every trial of a real model is refused.

## Shortlist

| Role | Candidate | Weights, GB | 32K x 2 requests, GB | Before a trial |
|---|---|---|---|---|
| Triage | Qwen3.5-9B Q4 | 5.6 | 9.1 | Review the licence |
| Code and reasoning | Qwen3.8-27B Q4 | 16.6 | 22.7 | Review the licence. The uploader edited the chat template |
| Code and reasoning | Qwen3.6-35B-A3B Q4 | 22.1 | 25.6 | Review the licence. All 36B parameters are resident, not the 3B that are active |
| Code and reasoning | Qwen4-35B-A3B Q4 | 35.2 | 39.6 | Confirm runtime support. Support split weight files in the runner |
| Independent challenger | Devstral Small 2 24B Q4 | 14.3 | 26.8 | Review the licence. The repository has a licence tag but no licence file |
| Independent challenger | Gemma 4 31B QAT Q4 | 17.7 | 26.6 | Review the licence page that the card links to. The publisher made this file |

By estimate, all six fit a 64 GB Mac mini and a 96 GB GPU, one at a time. On a 32 GB GPU all fit except Qwen4-35B-A3B. Running several together is a separate question for #32.

**Total and active parameters.** Qwen4-35B-A3B activates about 3B parameters for each token, but its files hold 57B: 35B in the model, a 20B n-gram embedding and a 2B draft module. Memory follows the total.

**DeepSeek is out of reach of the desktop hosts.** The published files are 167 GB (V4-Flash), 510 GB (V4.1-Flash) and 893 GB (V4-Pro). Only a 512 GB machine might hold V4-Flash; its cache size is unknown.

Not screened: GLM, Kimi, Nemotron, Mistral Small 4 119B and Mistral's newer preview models. The list is kept short because each entry needs a licence review and a full trial.

## Which to try first, by task

This is an order for trials, based on size, family and published configuration. **No quality was measured.**

| Task | First | Then |
|---|---|---|
| Compact triage | Qwen3.5-9B | none |
| Structured extraction | Qwen3.5-9B, with a schema | Devstral Small 2 24B |
| Coding | Qwen3.8-27B | Qwen3.6-35B-A3B |
| Protocol reasoning | Qwen3.8-27B | Gemma 4 31B |
| Quantitative explanation | Qwen3.8-27B. Tools compute the numbers | Gemma 4 31B |
| Independent review | Devstral Small 2 24B or Gemma 4 31B, because the author is a Qwen | none |

Qwen3.5-9B comes first overall: it is the smallest, and its estimate of 9.1 GB fits a machine with 16 GB.

**What a first real trial needs**

1. A person reviews the licence and sets `reviewed`. All six carry an Apache-2.0 tag.
2. A person approves the download, 5.6 GB for Qwen3.5-9B.
3. A host. The container used here has 4 processor cores, 16.9 GB of memory and no accelerator. That can hold only the 9B model, slowly.
4. An energy meter, or acceptance that energy stays unknown.
5. The blind evaluation of #4 and Session 06's runner. This repository cannot qualify a model by itself.

`inventory` found no installed runtime and no approved weights here. The only `llama-server` is a local build used with random weights.

## Runtimes

| Runtime | Version read | Qwen3.5 to 3.8 | Qwen4-35B-A3B | Devstral, Gemma 4 | DeepSeek V4, V4.1 | Ran here |
|---|---|---|---|---|---|---|
| llama.cpp | source in llama-cpp-python 0.3.38 | yes | unconfirmed | yes | yes, yes | yes, with random weights |
| MLX-LM | 0.32.2 | yes | no | yes | no, yes | no, needs Apple silicon |
| Transformers | 5.27.1 | yes | yes | yes | yes, no | no |
| vLLM | 0.35.0 | yes | no | yes | yes, yes | no, needs a GPU |

"Yes" means that the architecture is in the source. For Qwen4, llama.cpp and vLLM 0.35.0 name an earlier experimental architecture, and the llama.cpp source is older than the model. mlx-vlm 0.8.6 does have the Qwen4 architecture; it is not one of the planned runtimes.

The listed files are GGUF, which only the llama.cpp path loads. MLX-LM and vLLM trials need their own files in the manifest and are refused until then.

Tool calling is claimed by every shortlisted model's card or template. It has not been tested.

## Commands

```bash
node benchmarks/hardware/cli.mjs inventory [MODEL_DIR ...]
```

`inventory` lists processor, memory, accelerators, installed runtimes and model files. It downloads nothing. A file is `approved` only if its digest is in the manifest and its licence was reviewed.

```bash
node benchmarks/hardware/cli.mjs feasibility
```

```bash
node benchmarks/hardware/cli.mjs plan
```

`trial FILE.json` runs one trial. It refuses a real candidate until the terms are reviewed, the revision and digests are filled in, memory fits, and every meter is present or explicitly accepted as unknown. Each trial starts the server twice: once to size the prompt, then again so that the first request is cold.

## How memory is counted

Needs = all weights + (cache per token x context + fixed cache) x requests + 1 GB + 5% of weights. The fixed cache applies to sliding-window layers. The last two terms are an assumption until a trial measures them. A file smaller than the total parameter count allows is rejected as sized from active parameters. Memory of separate machines is never added together.

The native `models plan` command reports the GGUF architecture and sizes the full named shard set for one host. Its default buffer allowance is 512 MiB. An explicit `--memory-bytes` is an estimate envelope for comparing machines. A native trial checks the actual host's available memory and the operator budget before loading. Run the synthetic exact-fit, over-budget, missing-metadata and incomplete-shard cases from `native/python`:

```sh
uv run --locked pytest -q tests/model_registry/test_discover_plan.py tests/inference/trials/test_trial.py -k 'plan or sizing or context_cap or host_memory or gguf_shard'
uv run --locked pytest -q tests/inference/trials/test_trial_command.py -k 'check_and_run or without_a_model'
```

The second command exercises cold load, matched request groups and cleanup through the installed command interface with a synthetic server. The result labels the run synthetic and leaves energy and accepted-task cost unknown.

## Harness check

The runner was used once with `synthetic_gguf.py` output, a 0.5 MB model with random weights, on a 4-core cloud container. Load, two parallel requests, cold and warm timing and peak memory were all recorded. It shows that the harness works. Its speed is meaningless and is not reported as a result.

## Runtime bench with random weights

```bash
node benchmarks/hardware/runtime.mjs SPEC.json
```

**This measures the runtime path, not a model.** The real `llama-server` (source in llama-cpp-python 0.3.38, built for this processor) ran a 27M-parameter model with random weights, 4-bit, on a 4-core Xeon container without a network interface. Three repeats, 2026-12-25. Full result: `runtime-synthetic.v1.json`. The figures cannot be scaled to a candidate.

| Prompt tokens | First token, ms | First token, same prefix, ms | Output tokens/s |
|---|---|---|---|
| 500 | 71 | 17 | 1,033 |
| 1,500 | 307 | 41 | 840 |
| 3,500 | 1,221 | 93 | 274 |

| Requests at once | Output tokens/s, all | Latency p50, ms | Latency max, ms |
|---|---|---|---|
| 1 | 456 | 129 | 146 |
| 2 | 363 | 303 | 426 |
| 4 | 448 | 558 | 819 |

| Other | Result |
|---|---|
| Server start, file in memory | 168 ms. Switching models: 224 ms |
| Cancel | Caller free within 1 ms. Server idle after 11 ms while answering, up to 1.2 s while reading the prompt |
| Killed server | The running request failed as `backend_error`. A new server answered after 236 ms |
| Output bound to a schema | 16 of 18 valid. The other 2 held broken UTF-8 from the random model and were refused. With room for 8 tokens, all 18 were cut off |
| Peak memory | 343 MB, and no growth over 24 further prompts. With the server's own defaults it reached 1.6 GB and was still growing |
| Task success, cost per correct task, energy | Unknown |

The bench found four faults that the stand-in server had hidden: the unbounded prompt cache, an untyped error when a server dies during an answer, a length check that counted an emoji as two characters, and a server that outlived a crashed parent. All four are fixed.

## Reliability with the real server

```bash
node benchmarks/hardware/reliability.mjs SPEC.json
```

15 of 15 checks passed on 2026-12-26 with random weights. Full result: `reliability-synthetic.v1.json`.

| Check | Measured |
|---|---|
| Memory | 345 MB in use with all slots filled to about 90%, below the 1.8 GB reserved. A reservation of 4 MB was refused |
| Context limit | A longer prompt is refused as `context_exceeded` and not shortened. The next request works |
| Tokens | The same prompt counts 920 tokens alone, among four at once, and repeated |
| Streaming | Pieces equal the final text. None arrived after a stop |
| Schema | 4 of 8 valid. The 4 with room for 4 tokens were marked as cut off |
| Cancel while reading a prompt | Server busy for 0.96 to 1.02 s more. With `forget`: gone after 7 to 12 ms, ready again after about 0.4 s for this small model |
| Prompt text | Still in the server's memory after the answer. Gone with `forget` |
| Crash | The running request fails as `backend_error` and the next one works. Repeated crashes stop the restarts |
| Eviction | A model in use stays, an idle one makes room. No process is left after closing |

A real model takes seconds to load, so `forget` costs more there.

## Limits

- Only the llama.cpp path has run. The MLX-LM path is written but untested. vLLM and Transformers need their own launcher.
- Energy needs a wall meter or a reader passed to `runTrial`. Without one it is recorded as unknown.
- The operating system's page cache is not cleared, so "cold" means a new process, not a cold disk.

## Record

Tested at `e56267a` on Node 22.24.0 with locked dependencies and synthetic data: `node --import ./test/support/no-network.mjs --test test/hardware/*.test.mjs` gave 15 pass, 0 fail, 0 skipped. Backends are stand-ins in these tests. The author ran this. No person has repeated it.

Rollback: `git revert -m 1 MERGE`. The benches write only what the caller redirects to a file.
