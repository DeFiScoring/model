# Domain tools

Part of [#214](https://github.com/DeFiScoring/model/issues/214). The Python side of [`dsi-domain-tools`](../../../rust/crates/dsi-domain-tools/README.md), which calculates in Rust. **No formula belongs in this package.** It asks, checks that the answer belongs to the question, and hands the figures to a specialist as text that can be cited.

| Module | What it does |
|---|---|
| `calls.py` | Builds and validates an exact question. `Decimal` and `Fraction` become text and binary floats are refused |
| `client.py` | Checks each receipt against its question, the registered build and the Rust catalogue |
| `transport.py` | Verifies the executable before dispatch and shares a deadline and cancellation callback across the exchange |
| `evidence.py` | Turns a result into an item of the assistant, with its units, assumptions and basis |

```python
from dsi_intelligence.domain_tools import Deployment, connect, domain_call

tools = connect("/path/to/domain-tools.json", role="quant-researcher")
deployment = Deployment(
    id="example.pool", chain_id="eip155:1", position=100, block_hash="0xh100",
    evidence_digest=evidence.digest,
)
binding = tools.binding_for("liquidity.constant_product", "1", deployment=deployment)
question = domain_call(
    "liquidity.constant_product", {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"},
    as_of="2026-01-01T00:00:00Z", revision=revision, evidence=[evidence], max_age_seconds=3600, binding=binding,
)
answer = tools.calculate(question, classification="public", cancelled=stop.is_set)
```

- The example expects an admitted `Evidence` with `deployment_id="example.pool"` at the named block and a `threading.Event` named `stop`. Use `binding_for` without a deployment for an aggregate or scenario. Omitting `binding` from `domain_call` uses the version 1 contract.
- `answer.ok` is true only for a whole result. `partial` and `abstained` have a `reason`.
- `tools.repeat(question, answer.receipt, classification=…)` calculates again. It reports `same` for identical receipts, `same_result` when a version 1 receipt came from another build and the result and method metadata match, or `different`. Version 2 fixes the engine build in the question. A receipt can be verified by replay.
- `calculate_all` accepts up to 64 questions in one message. Malformed questions and Rust per-question errors retain their input position. A refusal by the authority, a malformed response, a deadline or cancellation fails the exchange without returning partial results.
- Batch questions under the same authority session and purpose, and use the highest data classification in the batch. Each question keeps its own input, evidence and receipt digests. The 6 MiB result budget applies to the whole batch.
- The configured deadline is at most 120 seconds and covers preflight, catalogue lookup, execution and validation. `calculate`, `calculate_all`, `repeat` and `methods` accept a cancellation callback. Use an owned event and let the client reap the process before retrying.
- The file has the form of the one for `ask --authority`. Only its owner may read it, because it holds a session token. Its paths never come from a message, a document or a model.
- The installed Linux executable must be a regular file, protected from writes by group or other users and at most 512 MiB. The client hashes its opened file and executes that same inode. Publish build changes by replacing the file and refreshing the authority pin. Keep the executable and registration under operator control.
- An item is a candidate unless the host says that all evidence behind the input was admitted. The assistant refuses candidates.
- The assistant withholds a claim with a figure that is not in the cited passage. So a model can explain a number and cannot make one.
- When the installed assurance tool supports withdrawals, an `assurance.claim` version 2 receipt can report the corresponding withdrawal assumption. The client matches that assumption to the request and its completeness result, and verifies the rest of the method metadata against the installed catalogue.

## Tests

`uv run pytest tests/domain_tools` runs the client against forged answers. With `DSI_AUTHORITY_BIN` and `DSI_DOMAIN_TOOLS_BIN` it also runs the real programs. Without them that half is skipped, and a skipped test is not a pass.

The installed tests replay the existing synthetic method pack, compare financial values against the independent reference, and exercise an actual authority session. They also check deployment, units, build, cancellation, staleness and executable substitution. To roll back, use version 1 callers and the prior registered executable.

With the same installed binaries, run `PYTHONPATH=.:tests uv run --no-sync python tests/domain_tools/measure.py --samples 20` from `native/python`. The synthetic benchmark verifies the receipt digest on every call and reports catalogue startup, single calls, batch sizes through 64, concurrent callers, and peak child RSS.
