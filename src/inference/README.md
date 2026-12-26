# Local inference gateway (#10)

`createGateway()` runs one request on one local model. It has no hosted fallback and never switches model after a failure.

| File | Job |
|---|---|
| `gateway.mjs` | Checks, authorizes, reserves, dispatches, validates and settles each request |
| `grants.mjs` | Asks the broker, redeems the grant before the work, watches it and settles it |
| `ports.mjs` | DSI's own scheduler and runtime |
| `upstream.mjs` | Loads the website scheduler and runtime instead, if the import gate allows every file |
| `providers/loopback.mjs` | llama.cpp `llama-server`, `mlx_lm.server` and vLLM over a Unix socket or loopback address |
| `providers/scripted.mjs` | Deterministic test backend. It runs no model |
| `preflight.mjs` | Compares the running server with its manifest and writes a smoke receipt |
| `sidecar.mjs` | Starts a server from a pinned binary, offline |
| `supervisor.mjs` | Loads models on demand within one memory budget, evicts idle ones, restarts crashed ones and stops one that exceeds its reservation |
| `embedder.mjs` | Embedder for the retrieval index (#12) |

## Rules it enforces

- A broker must allow the exact request, both on arrival and again at dispatch. Without a broker, every request is denied.
- Requests use the names of the capability policy (#3): operation `model_infer`, tool `model-gateway`, host `local-model`. The policy must pin `gateway.tool.digest`, which changes with any model binding.
- `sessionBroker(broker, session)` connects the capability broker. A withdrawn grant, a halt or a silent broker stops running work at the next check, every 250 ms by default. If settling fails, the broker keeps the full reservation charged.
- `timeout_ms` covers the whole request, including the permission checks and the wait in the queue. A cancellation or a halt ends any step, also for an embedding.
- Embeddings share the concurrency limit. A second one is refused as `overloaded`, and a generation waits for the slot.
- A request may name `model_digest`. It is refused if other bytes are served. The router always names it.
- A success without token counts or a ledger entry is returned as a failure.
- A cancelled request keeps its memory reserved until the backend has stopped.
- Tool calls from a model are returned as data with `executable: false`. Nothing runs them.
- `on_text` passes the answer on while it is written. It is an unchecked preview, it is refused together with a schema, and nothing arrives after a stop.
- `llama-server` keeps up to 8 GiB of earlier prompts outside its slots by default. The sidecar turns this off (`prompt_cache_mb: 0`), because that memory is not reserved and holds text of finished tasks.
- `memory_of(server)` lets the supervisor compare real memory with the reservation, after loading and after each use. A server above it is stopped and refused until `reset()`. This is a check at those moments and not a limit in between. Use `MemoryMax=` for that.
- **`llama-server` keeps the text of the last prompt in memory until the slot is used again.** `release({ forget: true })` stops the process after its last user, so the text goes with it and a cancelled prompt stops at once. The next request loads the model again. Use it for restricted text. No caller sets it yet.
- Every run is marked `unqualified`. Matching digests show which model ran, not how good it is.

## Known gaps

- The gateway ran against the capability broker (#3) by hand before that was merged: a normal run, a wrong purpose, another task and a halt during work gave the expected results. The committed tests use a stand-in.
- The website modules have not run here. The import gate refuses them until a person records a licence review, so conformance with INT-049 and INT-053 is untested.
- MLX-LM and vLLM adapters are tested against a stand-in server only. They report no build, template or context size, so their preflight is `incomplete`.
- The real `llama-server` ran with random weights only. See `benchmarks/hardware`.
- `llama-server` looks for a closed connection once a second. A cancelled caller is free at once, but the server works on for about a second, unless the lease is released with `forget`.
- The supervisor is not connected to a command yet. It was used with the real server in the runtime bench.
- If this process is killed outright, a model server can outlive it. Run both in one container or systemd unit.

## Record

Tested at `e56267a` on Node 22.24.0 with locked dependencies and synthetic data: `node --import ./test/support/no-network.mjs --test test/inference/*.test.mjs` gave 53 pass, 0 fail, 0 skipped. Backends are stand-ins in these tests. The author ran this. No person has repeated it.

Rollback: Stop work with `dsi inference stop`, then `git revert -m 1 MERGE`. The supervisor keeps no files that need a change.
