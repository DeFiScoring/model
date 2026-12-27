# Local model trials

Measures one admitted model on this machine against a scripted control ([#211](https://github.com/DeFiScoring/model/issues/211)). It downloads nothing, uses no hosted model, and a result is no qualification.

**No model has been tried yet.** No model is admitted, and the authority does not know the needed operation (see the [registry](../../model_registry/README.md)). Until then `trial run` ends as `blocked` and prints the next steps.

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

1. Every check that needs no server: files, licence, admission, expiry, memory, runtime, prompt, session, off switch. One refusal blocks the trial.
2. The control, with the same requests.
3. The server starts under the supervisor: pinned program, no network, own folder for its socket. A file that changed after the check stops the start.
4. The server has to say that it is the pinned build with the pinned weights, template, context and slots. No prompt goes out before that.
5. One request on the cold server, then a load that fills every slot, then twice that load, then one long answer that is cancelled.
6. The end, always: the server and all its workers are killed, because its slots still hold the last prompts.

The authority is asked for every request. The trial ends when it refuses, when the off switch is thrown, when the server ends or uses more memory than the profile reserves, after `--total-ms`, or with Ctrl-C. A receipt is made each time.

## Receipt

`dsi.trial-receipt.v1` (`receipt.v1.json`) has the result and its reasons, the exact parts of the model, the registry digest, the machine, latency (p50 and p95) of the completed requests, throughput, memory, structured answers (asked, valid, right), cancellation, cost and clean-up. It holds no prompt, answer, path or name of a person or host. `--out` never overwrites a file.

- `synthetic: true` marks a stand-in. Such a receipt can never support a qualification.
- `identity: incomplete` means that the server does not report everything. MLX-LM reports no build, template or context. With `--allow-incomplete` it can be measured, but its receipt cannot support a qualification.
- Cost per accepted task stays `unknown`, because nobody has reviewed an answer.

## Known gaps

- Only a stand-in server has run here. It proves the order, the limits and the clean-up, and says nothing about a model.
- vLLM and adapters cannot be started yet.
- MLX-LM runs as a module of a Python program. The program is resolved to its real path, so a virtual environment is not found. Its packages have to be listed in the runtime manifest.
- Memory is resident memory. The memory of a separate graphics card is not in it.
- If this program is killed outright (SIGKILL), a guard process ends the server, but no receipt is written and an empty folder of its socket stays in the temporary directory.
