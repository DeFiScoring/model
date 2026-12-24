# DeFi Scoring Intelligence (DSI)

A local-first engineering and research assistant for DeFi Scoring. It answers questions with citations, then supports supervised repairs and deterministic financial checks.

**Status: under construction. No capability or model is qualified.** The product website owns production, scoring methods and customer-facing AI. DSI reads pinned revisions of it and has no merge or deployment authority.

## Start

You need Node 22.16 or later in the 22 line, and Git.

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
