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

## Differences from the old code

| Old | Now | Reason |
|---|---|---|
| An integer beyond 2^53 - 1 was rounded | Refused as `unsafe_integer` | A digest must not hide a changed value |
| The last of two equal keys won | Refused as `duplicate_key` | The same |
