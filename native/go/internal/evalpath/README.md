# Which files are evaluation material

Part of #227. [`rules.v1.json`](rules.v1.json) decides which paths hold evaluation cases or answers. It is one file for all readers:

| Language | Copy | Readers |
|---|---|---|
| Go | this folder | Code index, planning, repair, worktrees |
| Python | `native/python/dsi_intelligence/core/evaluation-rules.v1.json` | Intake, knowledge releases, retrieval, memory, assistant |
| Rust | `native/rust/crates/dsi-isolation/data/evaluation-rules.v1.json` | The isolated runner |

Tests in each language fail when a copy differs. To change a rule, change all three copies, raise `version`, and add cases to `evaluation-paths.v1.json`, which has three copies too. Rules that cannot be read stop a program, or hold every file back.

## How a path is decided

1. A path that starts with the `prefix` and ends with the `suffix` of an exception loses the prefix. The spelling has to be exact.
2. A to Z become small letters, and a backslash becomes a slash. No other letter changes.
3. The path is held when any pattern of `held` matches.
4. A file that is not empty and has the bytes of a held file of the same tree is held under every name.

## Decisions

"Before" is the base revision `92456b5`. The order is index, planning, repair, worktree, runner, knowledge, assistant. `H` is held, `-` is shown.

| Case | Before | Now | Reason |
|---|---|---|---|
| `src/evaluation/`, also below `apps/x/` | `- - - H H H H` | Held by all | The readers disagreed. Such a folder can hold cases, so the strict answer counts |
| `src/operations/evaluation/`, `native/go/internal/*/evaluation/`, `native/python/eval/` | `H H H H H H H` | Held by all | No change. These are sources of evaluators. An agent that is measured must not read them |
| `docs/evaluation/*.md` | `- - - - - - -` | Shown by all | The method. The only exception, owned by #13 |
| `docs/evaluation/cases.json`, `tasks.jsonl` | `- - - - - - -` | Held by all | Data is not a method |
| `Docs/evaluation/`, `docs/Evaluation/` | `- - - H H H H` | Held by all | Another spelling is no way in |
| `x\eval\a.md` | `H - - - - - -` | Held by all | A backslash separates folders on some systems |
| `some-eval/`, `my_evaluation/` | `- - - - - - H` | Held by all | Folders of one evaluation |
| `evaluation-v2/`, `held out/`, `answerkey/` | `- - - - - - -` | Held by all | Other spellings of names that were held |
| `holdout.json`, `heldout-cases.json` | `- - - - - - H` | Held by all | Data that says what it is |
| `answers.json` | `- - - - - - H` | Held by all | As above. `src/answers.py` stays open |
| `blind.json`, `eval.json`, `evaluation.v1.json` | `- - - - - - -` | Held by all | As above |
| The bytes of a held file under another name | `- - - - - - -` | Held, see below | A renamed copy is the same answer |
| Goldens, `holdout.md`, `answers.md`, `fixtures/**/tasks.json`, `eval-cases.py` | `- - - - - - H` | Held by the assistant only | Expected output of ordinary tests. A repair has to run them. The assistant shows text to a person and a model, and there one file less costs little |

`evaluation-paths.v1.json` has each case as a path: `held`, `open`, and `assistant` for the last row.

## Copies

A reader can only find a copy when it sees the tree. The memory of agents sees single citations, and a release sees single documents. There a copy is found by the digests in the exclusion list of the evaluation owner, or because intake got both files. These lists stay outside of the runtime.

A paraphrase, a file with one more space, or a name in another alphabet is not found by any rule here. The content scan of the evaluator and the exclusion list are for these.

## What it binds

- **Index:** `extractor.evaluation` and the policy digest name the rules. Go and Python refuse a native index with older rules. Before serving content, the assistant also compares each indexed path and blob with the pinned tree.
- **Word cache of the assistant:** its key covers this file, the code that reads it and the exclusion list.
- **Worktree and runner:** both make the tree from Git for each job and compare its digest. Nobody may write over a file that was left out.

## Cost to know

- Three sets in `migration/domain/monitoring/vectors/sets/` equal files in `test/domain/anomalies/evaluation/`, so all readers hold them. A job of the runner cannot run the tests that read them. The `evaluation.v1.json` next to them and `native/python/tests/protocols/fixtures/answers.v1.json` are held by name.
- An index of the frozen JavaScript version is readable after the assistant checks each indexed path and blob against the pinned Git tree and the current exclusion rules. If the check refuses an index, rebuild it with the Go program. Go indexes produced with older policy digests also need a full rebuild before incremental updates.
- The intake review, queue and import manifest close exact aliases of evaluation bytes from the current inventory and the review history. The hold carries the review time so it supersedes an earlier approved import. Admissions from individual citations still require the evaluation owner's current exclusion list.
- Repository history checks protected Git blobs at the cited revision and at the current pinned revision before reading text. An ordinary path with a previously restricted version can still serve its permitted versions.


## Reproduce the handoff

The rule document has SHA-256 `f18be0705903891db2e0e62476967e1c0098f8981d908f0985546be48f91c239`. The published extractor and exclusion fixtures are pinned to this policy. Session 01 can reproduce the shared contract check against #399 through #2.

```bash
(cd native/go && go test ./internal/evalpath ./internal/index ./internal/planning ./internal/repair ./internal/worktree)
(cd native/rust && cargo test --locked -p dsi-isolation --test refusals evaluation)
(cd native/python && uv run --locked pytest tests/assistant/test_code_index.py tests/assistant/test_facts.py tests/intake/test_operator.py tests/datasets)
(cd native/python/eval && uv run --locked python -m unittest tests.native.test_marker_trial)
```

All inputs to the marker trial are invented. The memory probe receives an out-of-band digest, as it would from the evaluation custodian. Custody and revocation tests with a real owner's list need independent access. To rebuild an index after a refusal, use `dsi-engineering index build --repo CLONE --name OWNER/REPO --rev COMMIT`. Clear the derived search cache when rolling back the reader.
