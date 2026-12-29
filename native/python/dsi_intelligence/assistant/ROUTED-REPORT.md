# Routed attempt reporting

The routed response keeps its `dsi.routed-answer.v1` envelope and embeds a `dsi.routed-run-report.v1` report. The assistant answer receipt is sealed over the final redacted answer using the existing receipt format. The report carries no prompts, claim text, or reviewer explanations. Its model identity is the route's selected model identity.

Read `report.model_use` for aggregate dispatch attribution. Each attempt reports its own outcome, dispatch state, model, charged tokens, and elapsed time. `predispatch_denied` means the request was refused before reaching the provider. A failed port without dispatch evidence stays `unknown`; the scheduler charges its allowance when no settlement is available. The step charges and the report come from the same route accounting. Gateway accounting provides the ledger charge when available. `synthetic_backend` can remain unknown, and any model use still has development status regardless of the final answer.

Partial objections retain only surviving claims when all review items received an admissible verdict. The remaining claims still require a human. An incomplete or interrupted review withholds the draft. The review report records removed and retained counts. Withheld draft notes are also removed so they cannot echo an objection.

Verify with `uv run --locked pytest tests/assistant/test_attempt_reporting.py tests/assistant/test_routed.py tests/routing tests/telemetry` from `native/python`. Existing readers can continue to consume the original envelope. Reverting the reporting PR removes the embedded report while keeping gateway admission and routing enforcement.
