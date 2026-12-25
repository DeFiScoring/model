# Model and hardware qualification (#6)

**No candidate has been run. No candidate is qualified.** Revisions, file sizes, digests, licence tags and configurations come from the publishers' repositories on Hugging Face, read on 2026-12-24. No weight file was downloaded. Host figures still come from secondary sources, because vendor pages were unreachable. Nobody has reviewed the licences, so every trial of a real model is refused.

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
node benchmarks/hardware/cli.mjs feasibility
```

```bash
node benchmarks/hardware/cli.mjs plan
```

`trial FILE.json` runs one trial. It refuses a real candidate until the terms are reviewed, the revision and digests are filled in, memory fits, and every meter is present or explicitly accepted as unknown. Each trial starts the server twice: once to size the prompt, then again so that the first request is cold.

## How memory is counted

Needs = all weights + (cache per token x context + fixed cache) x requests + 1 GB + 5% of weights. The fixed cache applies to sliding-window layers. The last two terms are an assumption until a trial measures them. A file smaller than the total parameter count allows is rejected as sized from active parameters. Memory of separate machines is never added together.

## Harness check

The runner was used once with `synthetic_gguf.py` output, a 0.5 MB model with random weights, on a 4-core cloud container. Load, two parallel requests, cold and warm timing and peak memory were all recorded. It shows that the harness works. Its speed is meaningless and is not reported as a result.

## Limits

- Only the llama.cpp path has run. The MLX-LM path is written but untested. vLLM and Transformers need their own launcher.
- Energy needs a wall meter or a reader passed to `runTrial`. Without one it is recorded as unknown.
- The operating system's page cache is not cleared, so "cold" means a new process, not a cold disk.
