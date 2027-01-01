# Model registry

Says which local models exist, exactly what they are, and who allowed them to run ([#210](https://github.com/DeFiScoring/model/issues/210)). It reads files that are already on the machine. It downloads nothing, starts nothing and has no function that approves or qualifies a model.

See [OPERATING.md](OPERATING.md) for registry operations and [COMMISSIONING.md](COMMISSIONING.md) for candidate selection and the first specialist rehearsal.

**No model is registered, admitted or qualified today.** It knows nothing about product scores or grades.

## Identities

Each document has its own digest. A profile names the others by digest, so nobody can change a part and keep the profile.

| Document | What it fixes |
|---|---|
| `weights` | Files with size and SHA-256, family, upstream revision, quantizer, tokenizer, template, quantization, context, licence and its uses |
| `adapter` | Files and the one base that it belongs to |
| `runtime` | Backend, version, build and every program file that is pinned |
| `prompt` | One version of an instruction, by digest. The text is not in the catalogue |
| `profile` | The parts above, the digest of the specialist profile that uses them, context, slots, memory, kinds of task and scope |
| `profile` for retrieval | The same parts for a model that gives numbers and no text, with `retrieval` in place of a prompt and an output limit: see below |
| `admission` | A person lets one profile run in local trials until a date. It says nothing about quality |
| `qualification` | A person qualifies one profile for one kind of task and scope, on named receipts, until a date |

`null` means unknown. An unknown licence, revision, tokenizer, context or quantization stops the model, and so does an unknown template of a chat model or an unknown pooling of an embedder. The schema is `documents.v1.json`. A new form needs a new schema version, because old signatures are about the old form.

### Models for retrieval

A profile with `"schema": "dsi.retrieval-model-profile.v1"` describes a model of one `kind`:

| Kind | Also fixed |
|---|---|
| `embed` | Dimension, text form, query prefix, pooling, `min_similarity` |
| `rerank` | `min_rerank` |
| `entail` | What each output means (`labels`, in the order of the model), whether the passage or the claim comes first, `min_support`, `max_contradiction` |

- A threshold is the result of a calibration, so it has the digest of the questions behind it. Without one it is `null`, and the model can be tried but not qualified.
- `context_tokens` is the longest input. A longer one has to be refused, and never cut.
- `retrieval.py` gives the pin and the settings to `retrieval/`. The pin is about the whole profile, so every change makes stored results stale. `index_digest()` covers only what changes the vector of a passage. The retriever does not compare it yet, so for now an index is built again after every change.
- `connect()` gives the embedder or the reranker for `create_retriever()`, with the qualified threshold. It refuses a model without an admission, or without a qualification for the given kind of task, and asks again before every call. A withdrawal needs a newly opened registry. There is no port for `entail` yet.
- `server_options()` gives the arguments that `llama-server` needs for the kind, for `extra` of the [supervisor](../inference/README.md). No model for retrieval has been started.
- The router and `trial` leave these models out: `not_a_chat_model`. Nothing here measures one yet.

### From an installed file to a profile

1. `discover` finds the file and `describe` writes the known part of its manifest. The cache folder of Hugging Face holds links, so copy the files into a plain folder first.
2. A person fills in what is `null`, such as the licence, from its source.
3. `plan` gives the `serving` part. The estimate is `weights + slots × context × cache + allowance`. The cache is computed for 16-bit numbers from the layers and heads in the file. The allowance for buffers is an assumption of 512 MiB (`--allowance-bytes`). A model with another kind of state, such as Mamba, gets no plan.
4. A person signs the admission, and a [trial](../inference/trials/README.md) measures the real use. Only then is `memory_basis` `measured`.

The memory that is free includes the limit of a container or systemd unit. A separate graphics card is not looked at, so a plan is for main memory.

## Files of the operator

| File | Content |
|---|---|
| Catalogue | All documents, the requests that lead to the signed records, and `withdrawn`: digests that must not be used any more. Withdrawing needs no signature |
| Places | Digest of a document and the folder with its files. It is no part of an identity |

Only their owner may be able to write both files, because they decide which program runs. Keep them outside Git.

## Commands

| `dsi-intelligence models …` | Result |
|---|---|
| `discover DIR… [--catalogue FILE]` | Model files and server programs below these folders, what they say about themselves, and why the registry would refuse one. It follows no link and starts nothing |
| `plan DIR FILE…` | Context and memory for 1, 2, 4 and 8 slots that fit `--memory-bytes`, by default 80% of the memory that is free now. Exit code 1: does not fit, 6: not enough known |
| `describe gguf DIR FILE…` | Size, digest, template, context and quantization of installed files. What a file does not say is `null`, and a person fills it in |
| `digest KIND FILE.json` | Checks one document and prints its digest |
| `verify ID --catalogue FILE --places FILE` | Hashes every file. Exit code 3 when something differs |
| `status --catalogue FILE [--places FILE --verify] [authority]` | Every reason why a model may not run or is not qualified |
| `request admission\|qualification INPUT.json` | What a person has to sign |
| `apply admission\|qualification INPUT.json --envelope FILE authority` | Hands one signed decision to the authority |

- `authority` stands for `--program --state --anchor --policy --tools`, as for [approvals](../approvals/README.md).
- `INPUT.json` has `statement`, `context` and `authors`. A qualification also needs `receipts`.
- `apply` records test decisions as synthetic. The operator status path returns `test_authority_only` for a current test decision.
- `--min-version N` refuses an older copy, which could bring back a withdrawn model.

## Rules it enforces

- A model is found by its exact name or digest. Names such as `latest` are no valid names.
- Files are opened without following a link at any step. A file that others can write, or that changes while it is read, does not pass.
- The folder of a `safetensors` model or an adapter may hold no other file, because the server reads the whole folder.
- A GGUF file says its own template, context and quantization. A manifest that says something else is refused.
- The authority is asked again for every decision. No authority, an odd answer or an error means no.
- Rust refuses a signer who is one of the authors.
- A qualification needs completed real runs with a verified identity and exact task, profile, criteria and verdict lineage in the version 2 receipt. The approval binds the complete receipt digests. Synthetic results and version 1 receipts are available for inspection.
- Only the newest qualification of a profile counts. If it is withdrawn or expired, no older one comes back.

## Routing

`choose()` in `view.py` gives the entries to `routing/router.py`, which stays the only place that chooses. The decision then also has `registry_digest`, the exact parts of the model and the reasons of the registry. The parts are verified in the same process before a digest reaches the router. Two qualified profiles of the same weights for one task are refused until a person withdraws one.

## Known gaps

- The installed Rust authority supports `model_admit` and `model_qualify` with test principals. Installed-process tests verify the signed ledger and withdrawal, but this standing is not operational approval. Real admission and qualification require independently reviewed trust policy, the exact installed artifacts and a current human decision. [#286](https://github.com/DeFiScoring/model/issues/286)
- `unchanged()` compares size, times and file number, and does not hash again. A [trial](../inference/trials/README.md) hashes every file once, and looks for a change right before the start.
- Pinned program files do not include the shared libraries of the system.
- The digest of a tokenizer inside a GGUF file is not recomputed. The digest of the file covers its bytes.
- Everybody who can write as the operator can also change the files between the check and the start.
