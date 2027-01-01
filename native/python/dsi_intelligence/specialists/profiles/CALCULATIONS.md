# Financial claims from deterministic receipts

A specialist can cite a calculation field by quoting its complete output line and asserting the exact name, value and unit of that field in a bounded sentence. The guard checks the quote against the selected receipt and preserves the subject, chain, effective time, scenario request, status, warnings, engine and result digests. The field must be unique even when the same value or field is printed in two receipts. It is included in both the specialist and assistant claim so review and workflow publication carry it forward.

Version 2 specialist tool requests bind the complete task subject before the tool executes. For Rust receipts, the specialist recomputes the original call digest and checks the requested method, time, revision, chain, unit of account, ordered evidence digests, build, result and status against the Rust receipt. The claim carries the Rust receipt digest and the exact observation records, including block hash and observed and known times. The request namespace uses the host's subject for Rust v1. A Rust v2 binding that names a deployment must agree with the specialist task's deployment and chain. Continue to obtain Rust receipts from the registered transport.

When admitted observations name a deployment, the adapter requests a Rust v2 binding and checks the observed block and evidence digest. A quantitative claim about a real named deployment requires that binding. Synthetic and unscoped v1 calculations remain available. A receipt that carries a value also requires timely observations at the request cutoff.

The lending portfolio family can explain exact Rust health values and the lower or upper bounds that Rust returned for one named position. A bound stays a bound. The assistant names incomplete discovery or input observations and withholds an exact portfolio minimum when the result only supports a range.

Percent, basis points, prices and balances stay distinct. The verifier uses the explicit field unit or a unit fixed by the native method and request. It abstains for unsupported paths and display conversions. A loan-to-value receipt can also support a debt-to-collateral comparison. Both fields must be quoted from the same complete, observed receipt and have the same unit of account. The comparison uses the exact values returned by Rust. Derived arithmetic needs its own deterministic receipt. Stale or incomplete receipts cannot settle the financial value. Bounded diagnostics such as the age of a stale price or the unfilled part of an exhausted book keep their warning attached. Assumed scenarios keep their scenario identity and are labeled in the claim.

Each quantitative claim cites a single computation. Its mark follows from the receipt and method, including on review. Research estimates keep their own experiment digest and exact output field. A source statement keeps its separate citation path.

Computation citations keep the established evidence ID derived from the request, output and engine digests. The field binding also carries the full specialist receipt digest and the native call and receipt digests. Execution and review refuse two different receipts that would share one citation ID.

Run from `native/python` in the locked environment. Set `DSI_AUTHORITY_BIN` and `DSI_DOMAIN_TOOLS_BIN` to the programs built from the pinned revision for the real receipt cases. The tests use invented financial inputs and locally generated authority material.

```sh
uv run --locked --no-sync pytest -q tests/specialists/profiles/test_receipt_fields.py tests/specialists/profiles tests/workflows tests/assistant
```

The published cases exercise field substitution, repeated values, units, comparison direction, two scenarios, partial values, effective time, chain binding, and replay. The legacy source-statement and nonfinancial specialist routes retain their existing checks. Review and independent acceptance remain separate from this guard. For rollback, refuse unbound financial claims until the field check is available.

Run the explanation benchmark with the same installed binaries:

```bash
PYTHONPATH=.:tests uv run --locked --no-sync python tests/specialists/profiles/bench_explanations.py --repeat 3
```

The benchmark pairs fixed, plain-language controls with incorrect field, unit, comparison, certainty and causal statements. It verifies the native field and digest behind each retained claim and checks that bindings are stable across replays. The displayed control sentences and word counts let reviewers inspect clarity. The benchmark uses scripted replies and measures fidelity and withholding. Human comprehension requires a separate study.
