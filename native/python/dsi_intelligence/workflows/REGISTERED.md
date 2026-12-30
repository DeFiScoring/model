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
prompt and context digests, and output. Replay consumes responses in their recorded order and checks that the structured answer decodes from the receipted model text.
It makes no inference call. A new invocation resolves and checks the current model artifacts and qualification again. The report
continues to require independent evaluation and human review. Omit the registered backend file to use the offline workflow.
