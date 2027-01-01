# Domain tools

Part of [#214](https://github.com/DeFiScoring/model/issues/214). The Python side of [`dsi-domain-tools`](../../../rust/crates/dsi-domain-tools/README.md), which calculates in Rust. **No formula belongs in this package.** It asks, checks that the answer belongs to the question, and hands the figures to a specialist as text that can be cited.

| Module | What it does |
|---|---|
| `calls.py` | Builds a question. `Decimal` and `Fraction` become exact text, and a `float` is refused |
| `client.py` | `connect(file, role=…)` starts the program for each message. Every digest, the method, the times, the evidence and the registered program have to match, or the answer is refused |
| `evidence.py` | Turns a result into an item of the assistant, with its units, assumptions and basis |

```python
tools = connect("/path/to/domain-tools.json", role="quant-researcher")
question = domain_call(
    "liquidity.constant_product", {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"},
    as_of="2026-01-01T00:00:00Z", revision=revision, evidence=[evidence], max_age_seconds=3600,
)
answer = tools.calculate(question, classification="public")
```

- `answer.ok` is true only for a whole result. `partial` and `abstained` have a `reason`.
- `tools.repeat(question, answer.receipt, classification=…)` checks a receipt by calculating again: `same`, `same_result` when another program wrote it, or `different`. A receipt has no signature.
- `calculate_all` sends up to 64 questions in one message. That is much faster than one message for each.
- The file has the form of the one for `ask --authority`. Only its owner may read it, because it holds a session token. Its paths never come from a message, a document or a model.
- An item is a candidate unless the host says that all evidence behind the input was admitted. The assistant refuses candidates.
- The assistant withholds a claim with a figure that is not in the cited passage. So a model can explain a number and cannot make one.

## Continue an offline chain replay

A `chain.replay` continuation carries the prior `checkpoint` and an observed `Evidence` entry for that checkpoint's digest and chain. Use the capture and knowledge times from its admitted evidence. The Rust engine checks these against the call's `as_of` and rejects retained header or log timestamps that postdate the checkpoint capture. The client includes the checkpoint citation in the verified result receipt.

## Tests

`uv run pytest tests/domain_tools` runs the client against forged answers. With `DSI_AUTHORITY_BIN` and `DSI_DOMAIN_TOOLS_BIN` it also runs the real programs. Without them that half is skipped, and a skipped test is not a pass.
