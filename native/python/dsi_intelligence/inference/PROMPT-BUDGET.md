# Complete prompt accounting

A hard-budget generation needs an exact model binding and a trusted local `PromptCounter` with the same tokenizer and template digests. The callback receives the actual provider payload, including messages, template options, schema and the output limit. It must count the prompt that the pinned renderer will send to the tokenizer. It is an in-process port for an already authorized local renderer. A test renderer proves the accounting boundary. Existing development calls without a counter use an explicitly estimated allowance.

`Gateway.count_prompt` plans complete input plus reserved output. `Gateway.submit(token_budget=...)` requires an exact count and checks it against the allowance. After live capability discovery, dispatch rechecks model permission, the grant, and the count and payload digest. The meter and the authority reserve the same token total. A different provider input count withholds the answer. The settlement keeps reported usage and charges at least the reservation on a mismatch. A denied dispatch charges zero. The meter and grant use the same token counts available at interruption, charging the reservation if either count is unknown. A late reply cannot change the charge. The result can carry redacted `accounting` with measured or estimated prompt size, reserved output, settlement and the payload digest.

`Backend.prompt_fits` uses that planner for a candidate evidence set. `ask(..., prompt_fits=...)` keeps the first evidence group, explicit requirements and both sides of disagreements. The planner tries removing whole later groups, keeping support links together and relabeling admitted evidence. A required group that cannot fit produces an abstention. The reviewer request is counted independently from its final messages and completion reserve.

Local embedding and reranking callers can pass the remaining `token_budget` and an async or sync `check_qualification` callback bound to the exact model and task. The gateway rejects a reservation above the allowance and checks the callback with the worker grant before sending and before releasing scores or vectors. The numeric reservation uses the existing estimate and charges reported usage when available. Interrupted work returns promptly, settles once, and holds its slot and memory until the backend exits.

Run from `native/python` in the locked runtime.

```sh
uv run --locked --no-sync pytest -q tests/inference/test_prompt_budget.py tests/inference/test_dispatch_boundary.py tests/assistant/test_prompt_packing.py tests/telemetry
PYTHONPATH=tests uv run --locked --no-sync python -m tests.assistant.bench_prompt_budget
```

The comparison is a fixed synthetic byte renderer over multilingual evidence, long identifiers and decimal values. Its fixture distinguishes prompt boundary behavior from real tokenizer accuracy. Without a trusted counter for a registered model, keep hard-budget dispatch closed.
