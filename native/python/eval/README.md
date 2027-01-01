# dsi-eval: the independent evaluator

This package judges the DSI runtime. It is separate on purpose: the runtime never imports it, and it never imports the runtime. A result here does not qualify a model, a grade or a deployment.

Status: port of the JavaScript evaluator in progress ([#124](https://github.com/DeFiScoring/model/issues/124), [#125](https://github.com/DeFiScoring/model/issues/125), [#126](https://github.com/DeFiScoring/model/issues/126)). `parity/` holds one row for every old file and every old test, with its state.

## Use

You need Python 3.12 or 3.13. The package has no dependencies.

```bash
cd native/python/eval
python3 -m unittest discover -s tests -t .
```

The linter and the type checker are pinned in `uv.lock`:

```bash
uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked mypy
```

Some tests compare with the old JavaScript code. They need Node and `npm ci` in the root of the checkout. When the JavaScript is gone from the checkout, set `DSI_LEGACY_REPO` to the absolute path of another checkout, at the revision `COMPARED` of `tests/legacy.py` and after `npm ci`. Without either they are skipped, and a skipped test is not a pass.

## The native runtime in the tests

`tests/native/` measures the real runtime: the nine readers of the marker trial, arm C and the search bench. It fails without the programs below. It is never skipped.

| Needs | Found by | Install |
|---|---|---|
| Go of `native/go/go.mod`, a C compiler | `go` on `PATH` | `go mod download` in `native/go` |
| A Python with the packages of the runtime | `DSI_RUNTIME_PYTHON`, else `native/python/.venv/bin/python` | `uv sync --locked --no-dev --no-install-project` in `native/python` |

The tests build the Go programs once for each run, into a temporary folder. The Python only supplies packages: the code comes from this checkout.

`dsi_eval` never imports the runtime. It calls public commands and the process protocol. Three files reach further, each in a process of its own, because no public command shows what they need:

| File | What it asks |
|---|---|
| `tests/native/probe.go` | The facts of planning, and what the workbench hands to its writer. Built with `go build -overlay`, so `native/go` is not changed |
| `tests/native/runtime_parts.py` | The search by path with its text, a signed release, the memory store, the passages of an index and the packer |
| `adapters/repository_search.py` | Answers the jobs of the search bench. See `dsi_eval/benchmarks/README.md` |

## Rules

- Exact numbers only: `core.exact` refuses a float. Money and shares are integers or decimal texts.
- `True == 1` in Python. Compare JSON values with `core.canonical.same()`.
- Read JSON with `core.canonical.loads()`. It refuses a repeated key, NaN and integers beyond 2^53 - 1.
- Digest with `core.canonical.digest()`. The bytes are those of the old code; `tests/vectors/` holds known answers.
- Raise `DsiError(kind, code)`. Pass time and seeds in. Start processes with a list of arguments.
- Something that did not run is `unrun`, never a zero and never a pass.
- Expected answers of private cases never enter this repository, a log or a store of the runtime.

## Evaluation custody and receipt verification

The public development allocation is 35 engineering, 20 protocol research, 25 quantitative and 20 chain cases. A duplicate case ID is refused before a split is assigned. Linked families, root causes and protocol lineages remain grouped at the cutoff. The public development suite cannot qualify a candidate.

An independent decision can qualify a blind assessment only if the custodian scan was performed between registry closure and measurement and is still within the approved maximum age. The owner and each distinct evaluation role must resolve to registered people. The implementer may also be a registered builder. A legacy assessment can still be inspected when the scan time is unavailable.

On restart, use `portfolio.receipt.verify_receipt` with the stored aggregate and the evaluator-custodied plan, report, verdict, criteria register, scan and selected arm. Pass the evaluator's proof verifier again for a verified receipt. This recomputes the public aggregate without reading raw candidate outputs or exporting case IDs, findings or answers. `linkage` identifies the receipt format. Receipts remain evidence for an independent decision.

```bash
cd native/python/eval
uv run --locked python -m unittest discover -s tests/protocol -t .
uv run --locked python -m unittest discover -s tests/portfolio -t .
uv run --locked python -m tests.portfolio.bench_receipt
```

Reproduce against the exact base and keep real holdout custody, owner permissions and evaluation decisions outside Git. If rolling back, preserve stored receipts and the candidate/run snapshots. Suspended or withdrawn approval must be checked through the authority path before any use.

## Differences from the old code

| Old | Now | Reason |
|---|---|---|
| An integer beyond 2^53 - 1 was rounded | Refused as `unsafe_integer` | A digest must not hide a changed value |
| The last of two equal keys won | Refused as `duplicate_key` | The same |

The portfolio verdict describes evidence against the registered criteria. A budget violation stays visible even when the remaining cases pass. Preparing a provisional qualification record requires the original criteria and custodian scan and a fresh check of the independent identity proof that was bound at judgement. The record expires by the earlier of the receipt and artifact rights. Human authorization remains a separate operation.
