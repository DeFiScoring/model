# Read-only assistant (#13)

```bash
dsi-intelligence ask --website DIR --revision FULL_SHA --release none "QUESTION"
```

It needs two things under `DSI_HOME`:

- a code index of that revision. This package only reads one (`code_index.py`). It accepts `dsi-index` version 4 of the Go program and version 1 of the JavaScript reference. It refuses a damaged index, one of another extractor and one of another commit
- `research/exclusion.v1.json`, the evaluation exclusion list of #4: `{ "version", "ids", "digests", "families" }`. `--exclusion FILE` names another one. Without a list the command stops.

| Option | Effect |
|---|---|
| `--release GENERATION:SHA256 --knowledge FILE` | Also searches released research. FILE holds the arguments of `open_release_store()` plus `purpose` and `audience` |
| `--as-of TIME` | Refuses a revision that is newer |
| `--authority FILE` | The Rust authority decides what the model may read, in a session that the operator opened. See [approvals](../approvals/README.md#sessions-for-ask) |
| `--json` | Prints the full answer with its receipt |
| `--path PATH` | Plain word search over the named paths, without index or research. It needs the exclusion list as well |
| `--proposal REV` | With `--path`: also searches an unmerged revision and labels what it finds |

Exit code 5 means that it abstained. **Exit code 0 means that an answer was printed, not that its claims are settled**: look at `claims_to_review` and at the result of the receipt.

Files whose names suggest evaluation cases or answers (`held_out_path()` in `evidence.py`) are never shown, on any route. Names are a guess, so the exclusion list stays the real protection. A file with the same bytes as one of these is left out under any other name. The rules of every reader, and what only the assistant leaves out, are in [`evalpath`](../../../go/internal/evalpath/README.md).

## How a question is answered

1. **A question that no source can settle is refused before any search**: live state, a score or grade, safety or advice, a prediction.
2. **A question about the repository is answered from the index, without a model.** The question names something in backticks, a code name, a route, a table or a file. Each line of the answer is a fixed sentence about one index entry and cites the lines that show it.
3. **Any other question goes to retrieval.** Without `--backend` the command lists the verified passages and abstains. This is the default, because no model is qualified.

| Question | Example |
|---|---|
| Definition, callers, dependencies | "What calls `readEntry`?" |
| Impact and tests | "What could break if `readEntry` changes?" |
| Route and table | "Which handler serves /api/quote?" |
| History | "When did `src/cache.js` change?" It reads each version from Git and cites that commit |
| Differing values | "Do the code and the docs disagree about `TTL_S`?" It lists the values side by side and picks no side |

**History of one definition is limited.** Finding a function in an older version needs the extractor of the index, which this package does not have. Without it the answer lists the commits that hold exactly the indexed text and names the gap `other_versions_of_a_definition_not_read`. A caller that has the extractor passes it as `extract_facts` to `open_sources()`.

`--backend FILE` names one local server. The file must set `"allow_unqualified": true`, and `dsi-intelligence inference enable` must have been run. Fields are listed in `backend.py`.

## Several routes: `--routed`

```bash
dsi-intelligence ask --routed --backends FILE --website DIR --revision FULL_SHA --release none "QUESTION"
```

`climb()` from `dsi_intelligence/routing` tries the index first, then a local author and an independent reviewer when required. All steps share one budget (`--tokens`, `--seconds`), and a step without a token count is charged in full. Without `--backends` only the index can answer. The result `dsi.routed-answer.v1` retains its existing fields. Model and review steps also report `dispatched` and `synthetic`, with `null` for unknown values. `qualification` reports `model_use_unknown` when dispatch is unresolved and no dispatch was confirmed. A partial objection removes disputed claims and exposes the removal count. A surviving claim still needs human review. An incomplete review or invalidated citation withholds the affected routed answer.

FILE is a list of `{ id, use, family, config }`. `use` is `author` or `challenger`, and `config` is a backend file as above, with `"allow_unqualified": true`. A real router needs signed qualifications. None exists, so FILE selects a development router, and the output says that the run is unqualified.

`specialists.py` holds five development adapters:

| Specialist | What it does |
|---|---|
| Repository analyst, protocol researcher | Answer with checked claims. They use the same instructions and checks. Only the role profile and the kind of task that the router sees differ |
| Financial explainer | The same, but it can also read results that a tested program computed (`computed_source`). A figure of its own is withheld |
| Coding engineer | Returns proposed edits as data. Each has to fit the given file exactly once and stay in scope, outside tests and other verifiers. Nothing is written or run. It is reached through the port below and not through `ask` |
| Independent challenger | Sees claims, quotes and cited text. An objection withholds the claim. Its agreement changes nothing |

`engineering_port.py` gives the engineering application (#17) two calls: `explain` and `propose_edits`. A person's signed approval names the model file and the limit on calls and tokens, and it is checked before every call. The caller passes `authenticate`; this package verifies no signature itself. The port returns data and offers no way to write, run or merge. Nothing calls it yet.

## Stores

| Place under `DSI_HOME` | What it holds |
|---|---|
| `code-index/OWNER__REPO/COMMIT.json` | The code index. Read only |
| `code-index/OWNER__REPO.search/` | The word index of a revision: words, counts and positions, and no passage text. Written on the first search |
| `attempts/ask-*.jsonl` | The usage ledger of each run with a model |

The chosen passages are cut again from Git and verified. The word index is keyed by repository, commit, code index, exclusion list and the rule files, so a change of any of them builds a new one. A damaged file is rebuilt. That finds accidents only: someone who can write to `DSI_HOME` can still hide passages, but not change their text. **Research and answers are never stored**: each question opens the signed release again, so a new release or a revocation counts at once. Model identity is checked for each call.

The JavaScript reference has the same layout and another key, because its rule files differ. Each implementation therefore ignores and replaces the word index of the other.

## What is checked outside the model

1. Every passage is read again from Git and compared with its citation. Revoked, candidate, altered, wrong-repository and wrong-revision evidence is dropped before the model sees it.
2. Every claim must quote its evidence exactly. Its numbers, code names and `name is true` statements must match the cited text.
3. A claim that mentions a live or deployed state is withheld, because source code cannot show it. Only a plain denial such as "is not live" passes. Any claim that mentions a score, grade, rating or probability is withheld too, even a harmless one.
4. When admitted sources disagree, a claim that cites only one side is withheld.
5. A request carries the highest classification of its passages. A research passage has the access class of its record, and is `restricted` when that class is missing or unknown. The built-in policy allows public text only, so other research is refused. With `--authority FILE` the Rust authority decides instead, about each request.
6. Tool calls that a model proposes are counted and ignored.

## Does the claim follow from the quote?

`support.py` compares each claim with its evidence and finds one of three results:

- **withheld**: a fixed rule shows the claim to be wrong or unsupported. Examples are another chain, version or address, a testnet shown as mainnet, a changed unit, a wrong comparison, a past state told as present, an added cause, too much assurance from an audit, or a disagreement that is not stated.
- **literal**: one of two exact forms, and nothing else.
  - The claim repeats a whole sentence with the same signs, units, comparison marks and capitals. The sentence does not count in a list, table or comment, below a doubtful heading, or next to a sentence that limits it or takes it back.
  - The claim says "`name` is value", and one line does nothing but set that value. The line does not count in a string, in a condition or function, under a name such as `test` or `staging`, when it can be changed later, or when it is indented and its block is not visible.
  - A statement about safety or an audit never counts. Only the passage is read, so a heading or a later change outside it stays unseen. Part of this rests on a list of doubtful words, such as "outdated" or "example". **Such a list is never complete.** Session 06 wrote two fresh sets of wrong claims to defeat the rule: 3 of 41 and then 3 of 22 were still called literal. The cases of the first set and one of the second are fixed, two are open ("Deposits are paused. The opposite holds since May." and "Someone wrote on the forum. Deposits are paused."). The sets are small and an AI wrote them.
- **needs review**: everything else. The claim is shown with the open questions, and the receipt stays `incomplete`.

**The one deliberate difference from the JavaScript reference: a literal claim does not pass on its own.** `LITERAL_NEEDS_READER` in `support.py` is `True`. Such a claim is then reported as `needs_review` with the question `literal_not_read`, so its receipt stays `incomplete` until a person has read it. With `False`, or with the argument `literal_needs_reader=False` of one call, the result is that of the reference. Facts that are read from the index are not claims of a model and are not affected.

`review.py` makes a packet for each open claim and applies signed decisions. Only an authenticated person settles a claim. The caller names the claim that each signature is for, and passes `identity_of` of the trust policy, so an author or a reviewer with a second name counts as the same person. Agreement of a second model is counted and changes nothing. One objection, also from a model, withholds the claim.

Numbers, units, dates, clock times, versions and addresses are compared by value (`quantities.py`, `dates.py`). "300 seconds" supports "5 minutes", but the claim still goes to a reader with the question whether the conversion fits. A number from another table row, a missing scale such as "USD thousands", a default shown as a limit, or a date with another meaning is withheld.

**How well it works.** Three synthetic sets were written by separate agents that had not seen the rules. The table shows the first run of each set with the JavaScript reference, before any change made because of it. Nobody has reviewed the labels. This port gives the same verdict as the present reference on every case.

| Set | Unsupported claims withheld | Unsupported, left to a reader | Supported claims kept | Earlier rules on the same set: withheld, kept |
|---|---|---|---|---|
| 1, 90 and 40 claims | 42 | 48 | 31 | 15, 33 |
| 2, 70 and 70 claims | 40 | 30 | 38 | 40, 29 |
| 3, 45 and 45 claims | 19 | 26 | 25 | 20, 18 |

- No unsupported claim was accepted as literal in any set. Session 06 later found cases outside these sets, see above.
- **A wrong paraphrase that trips no rule is not detected.** In a separate check by Session 06, all 23 unsupported paraphrases went to a reader and none was withheld. The label is what protects the answer there, not detection.
- **The typed checks keep more supported claims, and they do not catch more unsupported ones.** On set 3 they withheld one fewer.
- About 55% of the supported claims in sets 2 and 3 were kept. The rest is lost, which costs answers and not correctness.
- Reader workload on set 3: 51 of 90 claims, and all 51 come with at least one open question.
- Set 2 was used for tuning afterwards. Its later result, 58 of 70 kept, says nothing about unseen claims. The rules were not changed after set 3.

## Research

A release is named `GENERATION:MANIFEST_SHA256`, so an answer pins the research that it read. Superseded, rejected and suspicious findings are left out and listed as gaps. A document is resolved again before the model sees it, so a passage withdrawn in the meantime is dropped. A record whose approval nobody checked is `unreviewed`: the answer names the gap `research_approval_not_checked`, and a claim that cites it always goes to a reader.

## Demo

```bash
python -m dsi_intelligence.assistant.demo --website DIR
```

It asks about cache failure versus miss, the Ethereum pilot and an unavailable deployment fact. A fourth case plays a hostile model, and all four of its claims are withheld. The model is a script, so the demo shows that the checks hold, not that a model answers well.

## Answers for another program

`dsi-intelligence serve` also answers the engineering program in Go (`service.py`). The first three questions read only, apart from the stored word index.

| Command | Answer |
|---|---|
| `retrieval.search` | Passages with their exact text, citation, state and marks, the release, the notice and what was left out |
| `retrieval.resolve` | The text behind up to 50 citations at this moment, or `ok: false` for one that was withdrawn |
| `memory.lookup` | Reviewed engineering experience without its text |

- The answers have no member for the access class, and the caller sends the text to a model as public. So only passages that a reviewer called `public` are given. The others are listed as `not_public`. Code counts as public, as it does for `ask`.
- `insufficient_evidence` and `no_eligible_evidence` are answers. A release, notice or store that does not hold is an error.
- `authenticated` says that the decision was checked when the entry was admitted. A lookup does not check that signature again.

`inference.propose_patch` (`proposals.py`) asks one local model for one patch and gives its text back. A message alone never starts a model:

1. The operator writes `DSI_HOME/engineering.v1.json` with mode 600: `{"backend": "/…/backend.json", "authority": "/…/authority.json", "role": "typescript-cloudflare-engineer"}`. The two files are those of `ask --backend FILE --authority FILE`. Without this file the answer is `model_not_configured`.
2. The Rust authority decides about each request in the session of that role. The shipped policy allows this role to call a model for the purpose `implement`.
3. The request has to name the same model and digest as the backend file. It cannot choose another file, model or role.

`actor` and `task_id` of the request are bound by its digest only. For the authority, the session says who asks. The reason of a refusal goes to standard error, and the answer says `policy_denied`. Nothing here applies a patch, and no model is qualified.

## Tests

`uv run pytest tests/assistant`. With `DSI_ENGINEERING_BIN=FILE`, the tests build their indexes with the Go program instead of reading recorded ones. The parity tests compare whole answers, digests, prompts, reviews and routes with the JavaScript reference and need `DSI_LEGACY_REPO`. Without it they are skipped, and recorded answers in `tests/assistant/fixtures` are checked instead. The code indexes there were built by the reference from synthetic repositories.

Native repository questions use extractor version 5. Rebuild any version 4 index for the pinned commit before using the version 5 reader. To disambiguate a Go method for an impact or test question, include its receiver and source path, for example `Which tests cover Worker.Run in queue/worker.go?`. Citations use the original Git blob at the pinned commit, including its original newline encoding.

## Open

- No real model has answered a question. Answer quality is unmeasured.
- For a question about the as-of cache, the right file was third of five passages. Ranking on real code needs work in #12.
- The index does not see every call, so "nothing found" is an abstention and not a "no".
- The labels of the claim sets need a person's review, and supported claims are still lost too often.
- The Python port was measured on made-up repositories only. The website figures of the reference were not repeated.

Rollback: revert the merge commit of the pull request. The stored word index is then unused. To free its space, delete `DSI_HOME/code-index/*.search`.
