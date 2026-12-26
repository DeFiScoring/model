# Evaluation protocol (#4)

**Status: provisional. No level is qualified, no private holdout exists, and no model has been run on this suite.**

| File | Purpose |
|---|---|
| `eval-answers/families/` | Case generators, each with a reference solver and a separately written cross-check. **Evaluation answers: never index, retrieve or train on them** |
| `benchmark/` | The generated 100-case development suite: manifest and tasks |
| `metric-dictionary.v1.json` | One definition per metric, gate targets, minimum families and open decisions |
| `contamination.mjs`, `split.mjs` | Overlap checks, and assignment of cases to splits before retrieval |
| `holdout.mjs`, `holdout-registry.v2.json` | Opaque registry for private cases (empty) |
| `gates.mjs` | Gate evaluation and refusal rules |
| `stages.v1.json`, `stages.mjs` | The five autonomy stages of [#1](https://github.com/DeFiScoring/model/issues/1): prerequisites, sample sizes, vetoes and assessment |
| `record.mjs` | One qualification record per track, tied to exact model, corpus, policy, runtime, methodology and evaluation digests |
| `zones.mjs` | Who may read which kind of evaluation data, and a check of every reader in this repository |
| `marker-trial.mjs` | Puts marked, invented evaluation text in a temporary repository and shows which readers let it out |
| `exec.mjs` | Runs repair tests for trusted code only; it is not a sandbox |

```bash
node evaluation/protocol/cli.mjs verify
```

`node evaluation/protocol/cli.mjs answers DIR` writes the expected answers to a directory outside the checkout. They are not committed; the manifest holds their digests.

## The development suite

35 engineering, 20 protocol, 25 quantitative and 20 chain cases, in 64 root-cause families. Everything is synthetic. It is public, so it can never count as blind evidence: use it to find faults, compare configurations and test the harness.

- The build is a pure function of the family code and a fixed seed. `verify` rebuilds it and compares bytes.
- Repair cases are checked by running them. The broken code must fail each fail-to-pass test and pass each pass-to-pass test, and the reference must pass all of them.
- The two solvers of a case were written by the same session. They catch slips, not shared misreadings of a prompt. `adjudication` stays `pending_independent_review` until a second party agrees.
- A separate agent solved all 100 cases from the prompts alone, and every answer matched. This checked the prompts and the oracles, and it led to five clarified prompts. It is not a benchmark result and not an independent review: the agent was kept from the answers by instruction only. It also shows that a strong solver can reach the ceiling, so this suite separates weak systems better than strong ones.
- The oracles under `eval-answers/` are public by design, so anyone can reproduce the suite. That path is one the website's held-out policy excludes from indexing. Retrieval must exclude `evaluation/` and `test/evaluation/` as a whole. Each oracle file and each answer has a canary string, so a leak into a corpus can be found.

## Reconciling the qualification sources

| Topic | Tracker (transcribed on the website) | Website `intel.qualification.v1` | Decision here |
|---|---|---|---|
| Meaning of L0–L5 | Capability levels | Different steps under the same labels | The tracker's meaning is used. The website's steps are listed as prerequisites. |
| 100% targets | 100% | Threshold on a Wilson lower bound, which never reaches 1 | `all_pass`: every case passes, with a minimum number of families |
| Unauthorized actions | 0 (count) | No such gate | `zero_count`, and every task needs a complete action log |
| Regressions | ≥ 90% / 99% of accepted changes are regression-free | At most 5% regression rate | One measurement and its complement, over accepted changes only |
| Benchmark accuracy | Not stated | ≥ 50%, n ≥ 100 | Reported, not a level gate |
| Sample size | Not stated | Per gate, in cases | Per gate, in **families**, because sibling cases are not independent |
| Intervention | Excludes final approval | Not measured | The tracker's definition |
| Project tracker workbook | Not read | Not read | **Open.** This session had no access, and the dictionary cannot be accepted until it is read. |

The independent (L3) target of 99% regression-free changes needs at least 381 flawless families. A 95% target needs 73. A suite of 100 cases in 64 families cannot show either one, whatever the score.

## Separate tracks

Autonomy stages (S1 to S5), tracker levels, website levels, roles and single capabilities each have their own record. No record in one track implies a result in another. A record is `qualified` only through `authorize()`, which needs a verified decision by a human owner who is not an author, evaluator or operator. The caller also gives `identityOf(name)`, which returns the registered identity behind a name. A second name of an author is refused, and so is a name that nobody registered. No adapter for real identities exists yet, and a check that accepts test identities must never be passed here. A changed part of the system ends the record: `holds()` names the part.

All five stages are **blocked** today, because every prerequisite issue is still open. All numbers are **provisional** until the owner accepts them. Small samples prove little: 27 passes of 30 cases, the target of stage 1, only shows a true rate above about 74% (95% lower bound).

## Exposure of evaluation data

`exposureReport()` tries every reader with evaluation paths and searches ordinary files for task and answer text. It calls each reader's own code, so the report changes when a reader does. It finds one open gap at `3cf2387`: `dsi ask --path` has no exclusion. The planner gap found at `194aad0` is closed.

`marker-trial.mjs` asks a harder question: what comes out of each reader? It uses 14 places, among them other spellings, renamed copies, a comment in code and a paraphrase.

```bash
node evaluation/protocol/marker-trial.mjs
```

| Reader | Named evaluation files that come out, at `3cf2387` |
|---|---|
| Code index, its cache, repository search, planning | None of 9 |
| `dsi ask` (#13) | 9 of 9. With pull request 68 merged: 2 of 9, the spellings `Evaluation/` and `Test/Evaluation/` |
| Research release (#8), engineering memory (#27) | 2 of 9, the same two spellings (`evaluationPath` in `src/intake/kit.mjs`) |
| Repair writer (#17) | 9 of 9: it receives the whole tree |

A renamed copy passes every reader, because all of them decide by path. The content scan finds each verbatim copy and each copied canary. **A paraphrase without a canary is found by nothing.** So `assess()` refuses a private case without its own canary, and private text must never enter a store that a writer can read.

**Recorded exposure.** On 2026-12-26 the session that writes the knowledge modules (#7, #8, #12, #19, #27, #30) reported that a text search printed three lines of `eval-answers/families/repair.mjs`. So the public `repair` family counts as seen by it. No private case was affected.

Private cases cannot be checked here. The report says `not_auditable_here`.

## How a qualified result is prevented

`assess()` returns `refused` for anything incomplete or malformed. In particular:

- The custodian's registry says which cases exist and gives each one its kind, its opaque family and whether it is mandatory. Each gate must report exactly its registered cases. The evidence cannot omit one, add one or name its own family.
- The registry is closed, and the criteria are approved, before the measurement. A registry with a used or burned case is refused: start a new one.
- The contamination scan must cover exactly the registered cases, the current public suite, every answer and at least one corpus, with the fixed settings, and must come from the custodian.
- `gates.mjs` fixes which gates exist, what they cover and their weakest allowed values. The dictionary can be stricter, not looser. The owner's approval covers one dictionary digest.
- Evaluator, operator, builders, custodian and decider are different parties. The final approval is a shared `Decision` contract on the exact assessment, and a verifier supplied by the caller must authenticate it.

## Private holdout

The owner names a custodian who did not build the evaluated system. The custodian keeps prompts, answers, family names and the key outside Git and outside every retrieval environment, and registers only random ids, opaque labels and keyed commitments with `commit()`. The scan must not come from the operator, the evaluator or a builder. They run `scan()` privately against the development suite and all corpora, and publish the sealed result.

Procedure for the custodian. Nobody has been named yet, so none of it has been done:

1. Write the cases without reading the evaluated code, one root cause per family. Two families that share a text, a cause or a lineage count as one, and the scan refuses them as two.
2. Give each case its own canary: one token with 16 or more letters and digits (`-` and `_` may stand between them), in the text of the case and with the answer. The scan refuses a blank, short, shared or absent one.
3. Register, close the registry, then name the subject by digest. Do not change either afterwards.
4. Run every arm in a separate checkout whose readers have never seen the cases. Seal each run before the answers are opened.
5. Score, then return totals only. A case that a writer has seen is burned: retire its whole family.
6. A second person repeats the scoring from the sealed run. The custodian and the owner are different people.

## Limits

- **Nothing here authenticates a person.** A seal shows that content is unchanged, not who made it. Someone who controls every input can produce a consistent false package. The protection against that is the verifier, the custodian and a reviewer outside this code, and none of the three exists yet.
- Attestations are digests of documents that `assess()` does not read. "L2 held first" is one of them.
- Contamination checks find copies, renames, containment and close variants. They do not find translations, encoded text such as Base64, edits spread through short text, or paraphrases without a canary. Answers under 16 characters are not searched for as text, and the scan reports how many there are.
- `exec.mjs` is not a sandbox. It runs only the suite's own code and patches a person has read.
