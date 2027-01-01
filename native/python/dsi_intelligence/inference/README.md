# Local inference gateway

`create_gateway()` runs one request on one local model. It has no hosted fallback and never switches model after a failure.

| File | Job |
|---|---|
| `gateway.py` | Checks, authorizes, reserves, dispatches, validates and settles each request |
| `grants.py` | Asks the broker, redeems the grant before the work, watches it and settles it |
| `ports.py` | The scheduler and the runtime, and the tokens for deadlines and cancellation |
| `scope.py` | Carries the evidence and the typed error of one call past the ports |
| `structured.py` | Checks JSON output against a small schema subset. Any other keyword is refused |
| `providers/loopback.py` | llama.cpp `llama-server`, `mlx_lm.server` and vLLM over a Unix socket or loopback address |
| `providers/http.py` | A strict HTTP/1.1 client for one request: no redirect, no proxy, no name lookup, bounded sizes |
| `providers/scripted.py` | Deterministic test backend. It runs no model |
| `preflight.py` | Compares the running server with its manifest and writes a smoke receipt |
| `sidecar.py` | Starts a server from a pinned binary, offline, with an argument list and a minimal environment |
| `supervisor.py` | Loads models on demand within one memory budget, evicts idle ones, restarts crashed ones and stops one that exceeds its reservation |
| `embedder.py`, `reranker.py` | Embedder for the retrieval index, and reranker for the retriever. Each needs a `task_id` of its own |
| `upstream.py`, `_gate.py` | Check the approval and the bytes of website modules. They are JavaScript and cannot run here, so the end is always a refusal |

`dsi-intelligence inference status|stop|enable` controls the emergency stop, and `inference pin BACKEND.json` prints the entry of a backend for the tools file of the authority. The gateway writes to the ledger of `telemetry` and keeps no store of its own.

## Rules it enforces

- A broker must allow the request. Generation authorizes it when it arrives and again after the model is chosen. A redeemed grant and model permission are checked before sending the request. Without a broker, every request is denied.
- Requests use the names of the capability policy: operation `model_infer`, tool `model-gateway`, host `local-model`. The policy must pin the digest in `gateway.tool`, which changes with any model binding.
- `session_broker(broker, session)` connects the capability broker. A withdrawn grant, a halt or a silent broker stops running work at the next check, every 250 ms by default. If settling fails, the broker keeps the full reservation charged.
- `approvals/worker.py` is such a broker for the installed `dsi-authority`. `ask --authority FILE` uses it.
- `timeout_ms` covers the whole request, including the permission checks and the wait in the queue. A cancellation or a halt ends any step, also for an embedding or a reranking. Cancelling the task of the caller has the same effect as its `CancelToken`.
- Embeddings and rerankings share the concurrency limit. A second one is refused as `overloaded`, and a generation waits for the slot.
- A reranking counts the query once for every text, because the server reads it again each time. `llama-server` needs `--reranking`, and a model that reads both ways needs `--ubatch-size` of at least the longest query with its text. A longer one is an error, and nothing is cut off. `mlx_lm.server` cannot rerank.
- A request may name `model_digest`. It is refused if other bytes are served. The router always names it.
- A success requires valid token counts and a confirmed settlement. Numeric inference charges actual prompt usage when known and the reservation otherwise. A numeric response above its reserved token allowance is withheld and the reported usage is charged.
- A cancelled request keeps its memory reserved until the backend has stopped.
- Tool calls from a model are returned as data with `executable: False`. Nothing runs them.
- `on_text` passes the answer on while it is written. It is an unchecked preview, it is refused together with a schema, and nothing arrives after a stop.
- `llama-server` keeps up to 8 GiB of earlier prompts outside its slots by default. The sidecar turns this off (`prompt_cache_mb=0`), because that memory is not reserved and holds text of finished tasks.
- `memory_of(server)` lets the supervisor compare real memory with the reservation, after loading and after each use. A server above it is stopped and refused until `reset()`. This is a check at those moments and not a limit in between. Use `MemoryMax=` for that.
- **`llama-server` keeps the text of the last prompt in memory until the slot is used again.** `release(forget=True)` stops the process after its last user, so the text goes with it and a cancelled prompt stops at once. The next request loads the model again. Use it for restricted text. No caller sets it yet.
- A server and the processes that it starts are one group. When the server ends for any reason, the rest of its group is ended, and its memory counts as free only after that.
- MLX-LM loads a folder. `weights_sha256` is then `model_digest(folder)`, over the name, size and bytes of every file. A link in the folder is refused.
- Every run is marked `unqualified`. Matching digests show which model ran, not how good it is.

## Known gaps

- The tests use a stand-in for the capability broker.
- MLX-LM and vLLM adapters are tested against a stand-in server only. They report no build, template or context size, so their preflight is `incomplete`.
- The real `llama-server` ran once by hand with random weights over a Unix socket. That proves the transport and says nothing about a model.
- `llama-server` looks for a closed connection once a second. A cancelled caller is free at once, but the server works on for about a second, unless the lease is released with `forget`.
- The supervisor is not connected to a command yet.
- If this process is killed outright, a small guard process ends the group of the model server. A process stays when the guard is killed too, when a worker leaves the group of its server, or when this process is killed in the moment between the start of the server and the message to the guard. A child that this process forked without starting another program delays the guard until that child ends. A container or a systemd unit covers these cases.
- A gateway belongs to one event loop at a time.
