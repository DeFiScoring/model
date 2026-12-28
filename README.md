# DeFi Scoring Intelligence (DSI)

A local-first engineering and research assistant for DeFi Scoring. It answers questions with citations, then supports supervised repairs and deterministic financial checks.

**Status: under construction. No capability or model is qualified.** The product website owns production, scoring methods and customer-facing AI. DSI reads pinned revisions of it and has no merge or deployment authority.

## Specialized AI model language priority

Python is the primary language for all specialist AI/ML, research, inference, data/feature pipelines and independent evaluation. Rust is the primary language for exact financial and blockchain computation, security, native tools and performance-critical kernels. Go and TypeScript are supporting infrastructure/client layers only. Reuse the native ports and existing interfaces. See [specialist model architecture](docs/architecture/specialist-model-portfolio.md) and [portfolio epic #209](https://github.com/DeFiScoring/model/issues/209). No new JavaScript, unauthorized model acquisition, training or hosted inference. A role profile or synthetic test is not a qualified model.

## Language migration

The owner has directed migration away from JavaScript. The target is Rust for deterministic computation, authority and CLI; Python for AI/research and independent evaluation; Go for engineering infrastructure; TypeScript for isolated integration clients. See the [architecture decision](docs/architecture/language-migration.md), [migration register](migration/README.md) and [migration epic #107](https://github.com/DeFiScoring/model/issues/107). Native implementation and qualification are in progress. Existing JavaScript remains temporarily as behavioral reference until reviewed cutover; no new JavaScript paths.

## Native AI development

For the current Python package, see [native/python/README.md](native/python/README.md). From `native/python`, use `uv sync --locked`, `uv run dsi-intelligence status` and `uv run pytest`. The independent evaluator is [native/python/eval](native/python/eval/README.md); never import it from the runtime. Rust builds and tests use the locked workspace in `native/rust/`. Existing Go and TypeScript are supporting interfaces; see their respective READMEs. All commands of the native `dsi` program run without JavaScript (#109). Removing the JavaScript still needs an independent comparison and the approval of a person (#110).

## Start (temporary legacy reference)

The existing legacy workflow below remains available until its native replacement is verified. For migration guard: `python3 migration/check_legacy.py`. To run legacy checks you need Node 22.18 or later in the 22 line, and Git.

```bash
npm ci
```

```bash
npm run check
```

Tests run offline. To rebuild the website compatibility lock, also clone the public website repository and fetch the pull requests named in `compat/int-map.v1.json`. See [compatibility.md](docs/architecture/compatibility.md).

## Layout

| Path | Contents |
|---|---|
| `contracts/` | Versioned JSON Schemas, exit codes and file ownership |
| `compat/` | Digest-pinned inventory of the website interfaces DSI depends on |
| `src/contracts`, `src/lib`, `src/git` | Shared validation, canonical JSON, errors and read-only Git access |
| `src/cli` | The `dsi` command |
| `docs/architecture/` | Decisions and the compatibility matrix |

Feature modules are listed with their issue in [`contracts/ownership.v1.json`](contracts/ownership.v1.json). Rules for contributors and agents are in [AGENTS.md](AGENTS.md). The programme is [#1](https://github.com/DeFiScoring/model/issues/1).
