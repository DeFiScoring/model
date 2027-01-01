# Local model trials

Measures one admitted model on this machine against a scripted control ([#211](https://github.com/DeFiScoring/model/issues/211)). It downloads nothing, uses no hosted model, and a result is no qualification.

The checked-in trials exercise synthetic local stand-ins. A real trial needs installed artifacts and current authority for [local model admission](../../model_registry/OPERATING.md). When an input is missing, `trial check` reports the reason before startup.

## Commands

| `dsi-intelligence trial …` | Result |
|---|---|
| `control [--repeats N]` | The scripted control alone: what the path around a model costs here |
| `pin ID --catalogue FILE` | The entry for the tools file of the authority. It changes with every part of the profile |
| `check ID …` | Every reason why the trial cannot start. It hashes the files and starts nothing |
| `run ID … [--out FILE]` | The trial and its receipt |

`…` stands for `--catalogue FILE --places FILE --authority FILE --memory-bytes N`. The authority file is the one of `ask --authority`: the places of the authority and an open session for `--role` (default `repository-analyst`). Also possible: `--prompt FILE` for the prompt that the profile names, `--repeats`, `--startup-ms`, `--request-ms`, `--total-ms`, `--rates FILE`, `--allow-incomplete`, `--min-version`.

Exit codes: 0 completed, 1 failed or cancelled, 6 blocked.

## Order of a trial

1. Check the files, licence, admission, expiry, observed host memory, runtime, prompt, session and off switch. An operator budget supplies a separate cap. Unknown host memory blocks startup.
2. The control, with the same requests.
3. Recheck admission after the control. The server then starts under the supervisor with a pinned program, no network and its own socket folder. The launch checks the same signed admission again and rejects expired or withdrawn standing. A file that changed after verification stops the start.
4. The server has to say that it is the pinned build with the pinned weights, template, context and slots. No prompt goes out before that.
5. One request on the cold server, then a load that fills every slot, then twice that load, then one long answer that is cancelled.
6. The end, always: the server and all its workers are killed, because its slots still hold the last prompts.

Before generation, recheck the admission selected for this trial and ask the inference broker for the individual request. The trial ends on refusal, emergency stop, server exit, a memory overrun, the run deadline or Ctrl-C. The run deadline covers the control and candidate after initial artifact verification. A trial receipt records the result and cleanup.

## Receipt

`dsi.trial-receipt.v1` (`receipt.v1.json`) has the result and its reasons, the exact parts of the model, the registry digest, the machine, latency (p50 and p95) of the completed requests, throughput, memory, structured answers (asked, valid, right), cancellation, cost and clean-up. It holds no prompt, answer, path or name of a person or host. `--out` never overwrites a file.

- `synthetic: true` marks a stand-in. Such a receipt can never support a qualification.
- `identity: incomplete` means that the server does not report everything. MLX-LM reports no build, template or context. With `--allow-incomplete` it can be measured, but its receipt cannot support a qualification.
- Cost per accepted task stays `unknown`, because nobody has reviewed an answer.

## Known gaps

- Only a stand-in server has run here. It proves the order, the limits and the clean-up, and says nothing about a model.
- vLLM and adapters cannot be started yet.
- Split GGUF profiles can be sized with every shard named. Candidate trials require a single GGUF until the runtime can verify the exact loaded shard set.
- MLX-LM runs as a module of a Python program. The program is resolved to its real path, so a virtual environment is not found. Its packages have to be listed in the runtime manifest.
- Memory is resident memory. The memory of a separate graphics card is not in it.
- If this program is killed outright (SIGKILL), a guard process ends the server, but no receipt is written and an empty folder of its socket stays in the temporary directory.
