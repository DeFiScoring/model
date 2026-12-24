# Model and hardware qualification (#6)

**No candidate has been run. No candidate is qualified.** The numbers in `candidates.v1.json` and `hosts.v1.json` are estimates from secondary sources or derived from them. Each one names its basis. Model cards and vendor pages were unreachable, so licence terms, revisions and file digests are still open.

## Shortlist

| Role | Candidate | Weights, GB | 32K x 2 requests, GB | Before a trial |
|---|---|---|---|---|
| Triage | Qwen3.5-9B Q4 | 6.2 | 9.6 | Pick one uploader. Files with the same label differ by 0.9 GB |
| Code and reasoning | Qwen3.8-27B Q4 | 16.6 | 22.7 | Confirm the revision and the cache size |
| Code and reasoning | Qwen3.6-35B-A3B Q4 | 22.3 | 25.7 | All 35B parameters are resident, not the 3B that are active. No Qwen3.8 model of this size was found |
| Independent challenger | Devstral Small 2 24B Q4 | 14.3 | 26.8 | Sources disagree on the context limit |

All four fit a 64 GB Mac mini, a 96 GB GPU and a 32 GB GPU one at a time, by estimate. Running two of them together is a separate question for #32.

DeepSeek V4-Flash needs more than 142 GB for its weights at 4 bits, and V4-Pro more than 800 GB. Neither fits a 64 GB, 96 GB or 128 GB machine. A 512 GB machine might hold V4-Flash; its cache size is unknown. Their active parameter counts, 13B and 49B, do not change this.

## Runtimes

| Runtime | Version read | Qwen3.5 and MoE | Devstral | DeepSeek V4 | Ran here |
|---|---|---|---|---|---|
| llama.cpp | source in llama-cpp-python 0.3.38 | yes | yes | yes | yes, with random weights |
| MLX-LM | 0.32.2 | yes | yes | V4 file absent | no, needs Apple silicon |
| Transformers | 5.27.1 | yes | yes | yes | no |
| vLLM | 0.35.0 | not checked | not checked | not checked | no, needs a GPU |

"Yes" means that the architecture is in the source. Tool calling is unknown for every candidate until it is tested.

## Commands

```bash
node benchmarks/hardware/cli.mjs feasibility
```

```bash
node benchmarks/hardware/cli.mjs plan
```

`trial FILE.json` runs one trial. It refuses a real candidate until the terms are reviewed, the revision and digests are filled in, memory fits, and every meter is present or explicitly accepted as unknown. Each trial starts the server twice: once to size the prompt, then again so that the first request is cold.

## How memory is counted

Needs = all weights + cache per token x context x requests + 1 GB + 5% of weights. The last two terms are an assumption until a trial measures them. A file smaller than the total parameter count allows is rejected as sized from active parameters. Memory of separate machines is never added together.

## Harness check

The runner was used once with `synthetic_gguf.py` output, a 0.5 MB model with random weights, on a 4-core cloud container. Load, two parallel requests, cold and warm timing and peak memory were all recorded. It shows that the harness works. Its speed is meaningless and is not reported as a result.

## Limits

- Only the llama.cpp path has run. The MLX-LM path is written but untested. vLLM and Transformers need their own launcher.
- Energy needs a wall meter or a reader passed to `runTrial`. Without one it is recorded as unknown.
- The operating system's page cache is not cleared, so "cold" means a new process, not a cold disk.
