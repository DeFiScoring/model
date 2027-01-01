# Registered local workflow candidates

For a version 2 workflow, pass `--backend FILE --authority FILE`. The backend JSON schema is `dsi.workflow-registry-backend.v1`.
Use the following fields with the approved local operator configuration.

| Field | Value |
|---|---|
| `catalogue`, `places`, `min-version` | Owner-only registry catalogue and places files, plus the minimum catalogue version as a positive decimal string |
| `registry_digest`, `profile_digest`, `model_id` | Exact catalogue and profile digests and the named model |
| `system` | Exact registered system prompt or null when the profile has no system prompt |
| `budget_bytes` | Positive integer local memory ceiling |

The worker session must grant the specialist role for task ID `task.workflow.` followed by the complete canonical
workflow request digest. Use the purpose allowed by the current worker policy, such as `study` for `quant-researcher`.
The registry must carry a current admission and a separate
qualification for the specialist profile ID with hyphens replaced by underscores. The qualification controls the context
ceiling. This adapter dispatches public, low-risk requests to an approved local chat runtime.

The workflow checks signed model admission and qualification, hashes the configured artifacts, and verifies a current worker grant
before starting the model. The gateway still authorizes the inference call. The workflow rechecks registry and worker standing
before attaching the answer. The run receipt binds the profile, artifacts, prompt and context digests, and output.

Pass `--backend FILE --authority FILE` to replay a registered bundle. The command checks the same model and task under
current registry and worker authority before the workflow and again before returning the replay result. Each check
settles its worker grant with zero inference usage. Replay consumes saved responses in order, compares their artifact
and qualification fields with the live registry, and checks that the structured answer decodes from the saved model text.
Replay starts no model process. A denied replay leaves the original bundle in place under the operator's retention policy.

The report still requires independent evaluation and human review. An unregistered development workflow uses its existing replay options.
