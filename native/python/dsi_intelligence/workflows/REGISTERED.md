# Registered local workflow candidates

For a version 2 workflow, pass `--backend FILE --authority FILE`. The backend JSON schema is `dsi.workflow-registry-backend.v1`.
Use the following fields with the approved local operator configuration.

| Field | Value |
|---|---|
| `catalogue`, `places`, `min-version` | Owner-only registry catalogue and places files, plus the minimum catalogue version as a positive decimal string |
| `registry_digest`, `profile_digest`, `model_id` | Exact catalogue and profile digests and the named model |
| `system` | Exact registered system prompt or null when the profile has no system prompt |
| `budget_bytes` | Positive integer local memory ceiling |

The worker session must grant the specialist role for purpose `answer` and task ID `task.workflow.` followed by
the complete canonical workflow request digest. The registry must carry a current admission and a separate
qualification for the specialist profile ID with hyphens replaced by underscores. The qualification controls the context
ceiling. This adapter dispatches public, low-risk requests to an approved local chat runtime.

The workflow checks the signed records, hashes the configured artifacts, verifies the acquired runtime against its pins, and
rechecks standing before attaching the answer. The model run and replay record bind the exact profile, artifact identities,
prompt and context digests, and output. Replay consumes the recorded response and makes no inference call. The report
continues to require independent evaluation and human review. Omit the registered backend file to use the offline workflow.

## Local operator sequence

1. Build from the reviewed commit with the pinned Rust, Go and Python toolchains. Run
   `python3 migration/install.py install --prefix "$PREFIX"` followed by `verify` and `health` with the same prefix.
   For an offline rehearsal, seed the locked dependencies first. Use a disposable Linux host with network egress denied
   and a cgroup memory limit. Keep the approved artifacts and bundles outside Git.
2. Run `"$PREFIX/current/libexec/dsi/dsi-intelligence" models status --catalogue "$CATALOGUE" --places "$PLACES" --verify`
   with the existing authority options (see `dsi-intelligence help models`). Verify that the exact local profile,
   candidate and specialist task have current standing. Review the catalogue floor and live revocations. Run
   `dsi-intelligence trial check MODEL_ID` with the same catalogue, places, authority and operator memory ceiling to
   diagnose local artifact, runtime and session availability. Match the approval scope to each operation.
3. Run the existing workflow with the pinned request, cohort, detached evidence, calculator and capability session.

   ```sh
   "$PREFIX/current/libexec/dsi/dsi-intelligence" workflow run "$REQUEST" \
     --cohort "$COHORT" --domain-tools "$DOMAIN_TOOLS" --knowledge "$KNOWLEDGE" \
     --website "$PINNED_GIT" --backend "$REGISTERED_BACKEND" --authority "$WORKER_AUTHORITY" --json
   "$PREFIX/current/libexec/dsi/dsi-intelligence" workflow verify "$BUNDLE" --json
   "$PREFIX/current/libexec/dsi/dsi-intelligence" workflow replay "$BUNDLE" \
     --domain-tools "$DOMAIN_TOOLS" --knowledge "$KNOWLEDGE" --website "$PINNED_GIT" --json
   ```

   The answer step refuses unless the local runtime and live authority agree. Verify the claim-level calculation bindings,
   admission and qualification digests and the exact used context in the workflow report. Replay compares the recorded
   bundle using the existing read-only command. It performs no generation and supplies no evidence of current eligibility.
4. Revoke the applicable admission or qualification through the human authority. Run the same request again to
   confirm refusal before a prompt is sent. For an emergency stop, use `dsi inference stop`. Preserve
   the current authority and revocation watermark during rollback. Independently review the resulting receipt and
   reproducibility evidence before reuse.

The registered workflow starts one pinned llama.cpp sidecar with one fully verified GGUF file and CPU-only generation.
It caps each slot at the smallest of the workflow, serving and qualification limits, and disables context shifting.
The operator budget, observable host or cgroup headroom, launch measurement and sampled process-group RSS are separate
checks. RSS includes shared pages counted by each process and sampling can miss transient peaks. Keep the cgroup
limit in place. If the sidecar exits before it becomes healthy, it may start once more within the original answer
deadline, after cleanup and another full preflight. There is no generation retry. A reply with a tool proposal, an
incorrect server identity or usage beyond the reserved context is withheld. Deterministic tools are called by the
workflow using the frozen request.

| Backend | Readiness for registered workflows |
|---|---|
| llama.cpp CPU, single GGUF | Uses the existing Unix socket, pinned build, live artifact and template checks, constrained response and sampled RSS. |
| llama.cpp CUDA or ROCm | Uses the same dialect. Enabling offload requires approved device and build binding, device memory measurements and separate capacity qualification. |
| MLX-LM | Existing local adapter, Apple Silicon unified memory. The preflight lacks build, template and context evidence for this path. |
| vLLM | Existing loopback adapter. Supervised startup, live identity evidence and device reservations remain open. |

Use `tests/workflows/test_registered_candidate.py` for the registry, local runtime, restart, refusal and recorded-replay
drill. Run it with the freshly installed Rust authority and domain tools to include the native-calculation case.
The installed-stack specialist drill also exercises the separate evaluator. Both use a synthetic model stand-in.
Real reasoning requires an installed admitted artifact, an operational authority, independent task evaluation and
current human qualification. A successful integration drill supplies no qualification.
