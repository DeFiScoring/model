# Read-only assistant (#13)

```bash
node src/cli/dsi.mjs ask --website DIR --revision FULL_SHA --release none "QUESTION"
```

It needs two things under `DSI_HOME`:

- a code index of that revision, made with `dsi index build`
- `research/exclusion.v1.json`, the evaluation exclusion list of #4: `{ "version", "ids", "digests", "families" }`. `--exclusion FILE` names another one. Without a list the command stops.

| Option | Effect |
|---|---|
| `--release GENERATION:SHA256 --knowledge FILE` | Also searches released research. FILE holds the arguments of `openReleaseStore()` plus `purpose` and `audience` |
| `--as-of TIME` | Refuses a revision that is newer |
| `--json` | Prints the full answer with its receipt |
| `--path PATH` | Plain word search over the named paths, without index or research. It needs the exclusion list as well |
| `--proposal REV` | With `--path`: also searches an unmerged revision and labels what it finds |

Exit code 5 means that it abstained. **Exit code 0 means that an answer was printed, not that its claims are settled**: look at `claims_to_review` and at the result of the receipt.

Files whose names suggest evaluation cases or answers (`heldOutPath()` in `evidence.mjs`) are never shown, on any route. Names are a guess, so the exclusion list stays the real protection.

## How a question is answered

1. **A question that no source can settle is refused before any search**: live state, a score or grade, safety or advice, a prediction.
2. **A question about the repository is answered from the index, without a model.** The question names something in backticks, a code name, a route, a table or a file. Each line of the answer is a fixed sentence about one index entry and cites the lines that show it.
3. **Any other question goes to retrieval.** Without `--backend` the command lists the verified passages and abstains. This is the default, because no model is qualified.

| Question | Example |
|---|---|
| Definition, callers, dependencies | "What calls `readEntry`?" |
| Impact and tests | "What could break if `readEntry` changes?" |
| Route and table | "Which handler serves /api/quote?" |
| History | "When did `readEntry` change?" It reads each version from Git and cites that commit |
| Differing values | "Do the code and the docs disagree about `TTL_S`?" It lists the values side by side and picks no side |

`--backend FILE` names one local server. The file must set `"allow_unqualified": true`, and `dsi inference enable` must have been run. Fields are listed in `backend.mjs`.

## Several routes: `--routed`

```bash
node src/cli/dsi.mjs ask --routed --backends FILE --website DIR --revision FULL_SHA --release none "QUESTION"
```

`climb()` from `src/routing` works through: index → local author model → review by a model of another family → abstain. All steps share one budget (`--tokens`, `--seconds`), and a step without a token count is charged in full. Without `--backends` only the index can answer. The result `dsi.routed-answer.v1` names each step, its cost and why it stopped.

FILE is a list of `{ id, use, family, config }`. `use` is `author` or `challenger`, and `config` is a backend file as above, with `"allow_unqualified": true`. A real router needs signed qualifications. None exists, so FILE selects a development router, and the output says that the run is unqualified.

`specialists.mjs` holds five development adapters:

| Specialist | What it does |
|---|---|
| Repository analyst, protocol researcher | Answer with checked claims. They use the same instructions and checks. Only the role profile and the kind of task that the router sees differ |
| Financial explainer | The same, but it can also read results that a tested program computed (`computedSource`). A figure of its own is withheld |
| Coding engineer | Returns proposed edits as data. Each has to fit the given file exactly once and stay in scope, outside tests and other verifiers. Nothing is written or run. It is reached through the port below and not through `ask` |
| Independent challenger | Sees claims, quotes and cited text. An objection withholds the claim. Its agreement changes nothing |

`engineering-port.mjs` gives the engineering application (#17) two calls: `explain` and `proposeEdits`. A person's signed approval names the model file and the limit on calls and tokens, and it is checked before every call. The port returns data and offers no way to write, run or merge. `src/engineering` does not call it yet.

## Speed

The first search of a revision stores its word index under `DSI_HOME/code-index`. It holds words, counts and positions, and no passage text. The chosen passages are cut again from Git and verified as before.

It is keyed by repository, commit, code index, exclusion list and the rule files, so a change of any of them builds a new one. A damaged file is rebuilt. That finds accidents only: someone who can write to `DSI_HOME` can still hide passages, but not change their text. **Research and answers are never stored**: each question opens the signed release again, so a new release or a revocation counts at once. Model identity is checked for each call.

Measured on 4 cores with `benchmarks/scaling/search.mjs`: 45 comparisons with and without the stored index for each corpus, and no answer differed.

| Corpus | Passages | Without, p50 / p95 | First question, p50 / p95 | Later, p50 / p95 | Same process, p50 / p95 | Peak memory, later |
|---|---|---|---|---|---|---|
| Made up, 500 files | 3,000 | 465 / 488 ms | 477 / 493 ms | 277 / 324 ms | 16 / 19 ms | 94 MB |
| Made up, 2,000 files | 12,000 | 1.02 / 1.12 s | 0.92 / 0.92 s | 316 / 352 ms | 23 / 33 ms | 114 MB |
| Made up, 6,000 files | 36,000 | 2.23 / 2.28 s | 2.02 / 2.03 s | 411 / 438 ms | 39 / 53 ms | 151 MB |
| Website, 6,013 files | 48,719 | 10.5 / 13.2 s | 8.4 / 8.5 s | 1.10 / 1.60 s | 112 / 553 ms | 345 MB |

Three runs without the index and for the first question, 20 later ones, 45 in one process. "First question" builds the index.

The whole command on the website took 22 to 24 s and 970 MB before this change, or 15 s with PR 67 as it was then. It now takes 1.2 s and 260 MB, and 8.3 s for the first question of a revision. What is left is mostly reading the 6,013-file code index (0.6 s).

## What is checked outside the model

1. Every passage is read again from Git and compared with its citation. Revoked, candidate, altered, wrong-repository and wrong-revision evidence is dropped before the model sees it.
2. Every claim must quote its evidence exactly. Its numbers, code names and `name is true` statements must match the cited text.
3. A claim that mentions a live or deployed state is withheld, because source code cannot show it. Only a plain denial such as "is not live" passes. Any claim that mentions a score, grade, rating or probability is withheld too, even a harmless one.
4. When admitted sources disagree, a claim that cites only one side is withheld.
5. A request carries the highest classification of its passages. A research passage has the access class of its record, and is `restricted` when that class is missing or unknown. The built-in policy allows public text only, so other research is refused until a person approves a policy for it.
6. Tool calls that a model proposes are counted and ignored.

## Does the claim follow from the quote?

`support.mjs` compares each claim with its evidence and returns one of three results:

- **withheld**: a fixed rule shows the claim to be wrong or unsupported. Examples are another chain, version or address, a testnet shown as mainnet, a changed unit, a wrong comparison, a past state told as present, an added cause, too much assurance from an audit, or a disagreement that is not stated.
- **literal**: one of two exact forms, and nothing else.
  - The claim repeats a whole sentence with the same signs, units, comparison marks and capitals. The sentence does not count in a list, table or comment, below a doubtful heading, or next to a sentence that limits it or takes it back.
  - The claim says "`name` is value", and one line does nothing but set that value. The line does not count in a string, in a condition or function, under a name such as `test` or `staging`, when it can be changed later, or when it is indented and its block is not visible.
  - A statement about safety or an audit never counts. Only the passage is read, so a heading or a later change outside it stays unseen. Part of this rests on a list of doubtful words, such as "outdated" or "example". **Such a list is never complete.** Session 06 wrote two fresh sets of wrong claims to defeat the rule: 3 of 41 and then 3 of 22 were still called literal. The cases of the first set and one of the second are fixed, two are open ("Deposits are paused. The opposite holds since May." and "Someone wrote on the forum. Deposits are paused."). The sets are small and an AI wrote them. Until the owner decides whether `literal` may be shown without a reader, read those claims as well.
- **needs review**: everything else. The claim is shown with the open questions, and the receipt stays `incomplete`.

`review.mjs` makes a packet for each open claim and applies signed decisions. Only an authenticated person settles a claim. The caller names the claim that each signature is for, and passes `identityOf` of the trust policy, so an author or a reviewer with a second name counts as the same person. Agreement of a second model is counted and changes nothing. One objection, also from a model, withholds the claim.

Numbers, units, dates, clock times, versions and addresses are compared by value (`quantities.mjs`, `dates.mjs`). "300 seconds" supports "5 minutes", but the claim still goes to a reader with the question whether the conversion fits. A number from another table row, a missing scale such as "USD thousands", a default shown as a limit, or a date with another meaning is withheld.

**How well it works.** Three synthetic sets were written by separate agents that had not seen the rules. The table shows the first run of each set, before any change made because of it. Nobody has reviewed the labels.

| Set | Unsupported claims withheld | Unsupported, left to a reader | Supported claims kept | Earlier rules on the same set: withheld, kept |
|---|---|---|---|---|
| 1, 90 and 40 claims | 42 | 48 | 31 | 15, 33 |
| 2, 70 and 70 claims | 40 | 30 | 38 | 40, 29 |
| 3, 45 and 45 claims | 19 | 26 | 25 | 20, 18 |

- No unsupported claim was accepted as literal in any set. Session 06 later found cases outside these sets, see below.
- **A wrong paraphrase that trips no rule is not detected.** In a separate check by Session 06, all 23 unsupported paraphrases went to a reader and none was withheld. The label is what protects the answer there, not detection.
- **The typed checks keep more supported claims, and they do not catch more unsupported ones.** On set 3 they withheld one fewer.
- About 55% of the supported claims in sets 2 and 3 were kept. The rest is lost, which costs answers and not correctness.
- Reader workload on set 3: 51 of 90 claims, and all 51 come with at least one open question.
- Set 2 was used for tuning afterwards. Its later result, 58 of 70 kept, says nothing about unseen claims. The rules were not changed after set 3.

## Research

A release is named `GENERATION:MANIFEST_SHA256`, so an answer pins the research that it read. Superseded, rejected and suspicious findings are left out and listed as gaps. A document is resolved again before the model sees it, so a passage withdrawn in the meantime is dropped. A record whose approval nobody checked is `unreviewed`: the answer names the gap `research_approval_not_checked`, and a claim that cites it always goes to a reader.

## Demo

```bash
node src/assistant/demo.mjs --website DIR
```

It asks about cache failure versus miss, the Ethereum pilot and an unavailable deployment fact. A fourth case plays a hostile model, and all four of its claims are withheld. The model is a script, so the demo shows that the checks hold, not that a model answers well.

## Open

- No real model has answered a question. Answer quality is unmeasured.
- For a question about the as-of cache, the right file was third of five passages. Ranking on real code needs work in #12.
- The index does not see every call, so "nothing found" is an abstention and not a "no".
- The labels of the claim sets need a person's review, and supported claims are still lost too often.

## Record

Tested at `8f38e8a` on Node 22.24.0 with locked dependencies and synthetic data: `node --import ./test/support/no-network.mjs --test test/assistant/*.test.mjs` gave 76 pass, 0 fail, 0 skipped. The author ran this. No person has repeated it.

Verified answers per minute, median of 5 runs on 4 cores (`benchmarks/scaling/throughput.mjs`): **1,356 for 30 questions and 1,376 for 60**. The model is a script that takes no time, so this is the cost of search, checks and receipts only.

Rollback: revert the merge commit of the pull request, `git revert -m 1 MERGE`. The stored word index is then unused. To free its space, delete `DSI_HOME/code-index/*.search`. Nothing else is stored.
