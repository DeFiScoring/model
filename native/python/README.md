# DSI Python intelligence runtime

The local runtime for research, retrieval, model access, question answering and engineering memory. It replaces the JavaScript modules listed in [#117](https://github.com/DeFiScoring/model/issues/117), [#118](https://github.com/DeFiScoring/model/issues/118), [#119](https://github.com/DeFiScoring/model/issues/119) and [#120](https://github.com/DeFiScoring/model/issues/120). The architecture is in [`docs/architecture/language-migration.md`](../../docs/architecture/language-migration.md).

No model is qualified. Hosted inference is off. All committed data is synthetic.

## Install and run

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or 3.13. Node is not needed.

| Command, in `native/python` | Purpose |
|---|---|
| `uv sync --locked` | Install the exact versions of `uv.lock` |
| `uv run dsi-intelligence help` | List the commands |
| `uv run dsi-intelligence status` | Version, contracts, private stores and what is unavailable |
| `uv run pytest` | All tests. Outbound network connections are blocked |
| `uv run ruff check .` | Lint |
| `DSI_LEGACY_REPO=DIR uv run pytest` | The same, and compare with the JavaScript reference. Needs Node and a checkout with `npm ci` done |
| `DSI_AUTHORITY_BIN=FILE uv run pytest tests/approvals` | Approvals against the real `dsi-authority` program |
| `DSI_AUTHORITY_BIN=FILE DSI_DOMAIN_TOOLS_BIN=FILE uv run pytest tests/domain_tools` | Calculations by the real `dsi-domain-tools` program, allowed by the real authority |
| `DSI_ENGINEERING_BIN=FILE uv run pytest tests/assistant tests/entrypoints` | The assistant on indexes that the Go program builds. Not together with `DSI_LEGACY_REPO`, because the JavaScript reference refuses them |
| `DSI_LEGACY_REPO=DIR uv run python tests/moved_home.py FILE` | Write the committed private home again that `tests/test_moved_stores.py` opens |
| `uv build --wheel` | Build the wheel. It carries a copy of `/contracts/schemas` |

## What is here

| Package | Command | What it does |
|---|---|---|
| [`intake`](dsi_intelligence/intake/README.md) | `intake` | Research catalogue, offline imports, extraction in a restricted process, quarantine and rights |
| [`knowledge/release`](dsi_intelligence/knowledge/release/README.md) | `release` | Admission, signed releases, revocation and contamination |
| [`protocols`](dsi_intelligence/protocols/README.md) | | Protocol dossiers with two clocks, and the graph of relationships |
| [`retrieval`](dsi_intelligence/retrieval/README.md) | `retrieval` | Exact, lexical and optional semantic search, evidence packs and contradictions |
| [`inference`](dsi_intelligence/inference/README.md) | | Gateway to local model servers |
| [`routing`](dsi_intelligence/routing/README.md) | `route` | Which local route a task takes, and why |
| [`telemetry`](dsi_intelligence/telemetry/README.md) | `inference` | Usage ledger, budgets and the emergency stop |
| [`assistant`](dsi_intelligence/assistant/README.md) | `ask` | Answers with checked citations, or an abstention |
| [`memory`](dsi_intelligence/memory/README.md) | | Accepted repair history and its invalidation |
| [`research`](dsi_intelligence/research/README.md) | `research` | Research gaps and maintenance |
| [`approvals`](dsi_intelligence/approvals/README.md) | `approvals` | Asks the Rust authority who decided, and runs one effect for one signed decision |
| [`domain_tools`](dsi_intelligence/domain_tools/README.md) | | Asks the Rust engines for exact calculations and checks the receipts |
| [`recovery`](dsi_intelligence/recovery/README.md) | `restored` | Says whether a restored copy of the private stores is older than its watermarks |

**What works today without the Rust authority and without a model:** the catalogue, imports into quarantine that a second person approved in the manifest, repository questions from a code index, the route explanation and the research plan. Admissions need the Rust authority. [`approvals`](dsi_intelligence/approvals/README.md) connects it, and `dsi-intelligence approvals` carries out one signed decision about rights, a passage, an entry of the engineering memory or a research gap. [`ACCEPTANCE.md`](ACCEPTANCE.md) says what was checked and what is missing.

## Borders

- **Rust decides about approvals.** Every admission needs an `authenticate` function. [`approvals`](dsi_intelligence/approvals/README.md) asks the program of [#114](https://github.com/DeFiScoring/model/issues/114). Without a connected authority, `core/authority.py` refuses each question.
- **Rust does the financial calculations.** Nothing here computes a score, a grade or a probability.
- **Go owns the code index.** Python only reads the index, and it accepts the ones of the Go program.
- **Session 06 owns `eval/`.** The runtime never imports it, and never reads its cases.
- **Processes** talk through version 1 of the shared protocol in [`migration/contracts`](../../migration/contracts/README.md). `core/wire.py` is the client. `dsi-intelligence serve` answers `cli.run` for the native command line and [four questions](dsi_intelligence/assistant/README.md#answers-for-another-program) of the engineering program. A message is never an authorization.

## Rules for the port

- A JavaScript module `a-b.mjs` becomes `a_b.py`, and an export `doThing(x, { someOption })` becomes `do_thing(x, *, some_option)`. An `async` function stays `async`. Records keep their exact field names.
- Stored files, digests, error codes and exit codes stay the same, so an existing private store opens unchanged.
- Regular expressions of the legacy rules go through `core/jsre.py`. Python gives `$`, `\d`, `\w`, `\b` and `\s` another meaning.
- New documents and messages are read with `core/strict.py`. Stored documents of the legacy version are read with `core.canonical.loads`, because that version accepted more forms.
- `tests/<area>/legacy_map.json` names the Python counterpart of every legacy source file and test. `tests/test_legacy_map.py` checks it.

## Dependencies

| Package | Reason |
|---|---|
| `jsonschema`, `referencing` | The shared contracts are JSON Schema files |
| `regex` | Unicode classes and lookbehind of any width, which the legacy rules use |
| `cryptography` | Ed25519 signatures of knowledge releases |

Not used, because nothing here needs them yet: PyTorch and Hugging Face (a model runs in its own local server process), SciPy, Polars and Pydantic (the shared schemas already validate every boundary).
