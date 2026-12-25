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
| `--path PATH` | Plain word search over the named paths, without index or research. It leaves out evaluation paths |
| `--proposal REV` | With `--path`: also searches an unmerged revision and labels what it finds |

Exit code 5 means that it abstained.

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

`--backend FILE` names a local server. The file must set `"allow_unqualified": true`, and `dsi inference enable` must have been run. Fields are listed in `backend.mjs`.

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
- **literal**: the claim repeats a whole statement, or says "`name` is value" where the evidence gives one value.
- **needs review**: everything else. The claim is shown with the open questions, and the receipt stays `incomplete`.

`review.mjs` makes a packet for each open claim and applies signed decisions. Only an authenticated person settles a claim. Agreement of a second model is counted and changes nothing. One objection, also from a model, withholds the claim.

**How well it works.** Another agent wrote 130 synthetic claims without seeing the rules. First run, before any change:

| | Withheld | Needs review | Literal |
|---|---|---|---|
| 90 unsupported claims | 42 (earlier rules: 15) | 48 | 0 |
| 40 supported claims | 9 (earlier rules: 7) | 24 | 7 |

So the rules catch about half of the wrong claims, and 9 of 40 correct ones are lost, mostly because a number was converted or rounded in words. No wrong claim was accepted as literal. The other half needs a reader. One rule was corrected afterwards, so the set, `test/assistant/claim-cases.v1.json`, no longer measures unseen claims. Nobody has reviewed its labels.

## Research

A release is named `GENERATION:MANIFEST_SHA256`, so an answer pins the research that it read. Superseded, rejected and suspicious findings are left out and listed as gaps. A document is resolved again before the model sees it, so a passage withdrawn in the meantime is dropped.

## Demo

```bash
node src/assistant/demo.mjs --website DIR
```

It asks about cache failure versus miss, the Ethereum pilot and an unavailable deployment fact. A fourth case plays a hostile model, and all four of its claims are withheld. The model is a script, so the demo shows that the checks hold, not that a model answers well.

## Open

- No real model has answered a question. Answer quality is unmeasured.
- Retrieval takes about 23 s for each question on the website repository, because it splits the whole repository into words on every start. That belongs to #12. Index answers take about 1 s.
- For a question about the as-of cache, the right file was third of five passages. Ranking on real code needs work in #12.
- The index does not see every call, so "nothing found" is an abstention and not a "no".
