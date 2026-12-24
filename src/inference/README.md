# Local inference gateway (#10)

`createGateway()` runs one request on one local model. It has no hosted fallback and never switches model after a failure.

| File | Job |
|---|---|
| `gateway.mjs` | Checks, authorizes, reserves, dispatches, validates and settles each request |
| `ports.mjs` | DSI's own scheduler and runtime |
| `upstream.mjs` | Loads the website scheduler and runtime instead, if the import gate allows every file |
| `providers/loopback.mjs` | llama.cpp `llama-server`, `mlx_lm.server` and vLLM over a Unix socket or loopback address |
| `providers/scripted.mjs` | Deterministic test backend. It runs no model |
| `preflight.mjs` | Compares the running server with its manifest and writes a smoke receipt |
| `sidecar.mjs` | Starts a server from a pinned binary, offline |
| `embedder.mjs` | Embedder for the retrieval index (#12) |

## Rules it enforces

- A broker must allow the exact request, both on arrival and again at dispatch. Without a broker, every request is denied.
- A success without token counts or a ledger entry is returned as a failure.
- A cancelled request keeps its memory reserved until the backend has stopped.
- Tool calls from a model are returned as data with `executable: false`. Nothing runs them.
- Every run is marked `unqualified`. Matching digests show which model ran, not how good it is.

## Known gaps

- The website modules have not run here. The import gate refuses them until a person records a licence review, so conformance with INT-049 and INT-053 is untested.
- MLX-LM and vLLM adapters are tested against a stand-in server only. They report no build, template or context size, so their preflight is `incomplete`.
- The real `llama-server` check used random weights. See `benchmarks/hardware`.
