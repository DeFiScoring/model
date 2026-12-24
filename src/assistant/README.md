# Read-only assistant (#13)

```bash
node src/cli/dsi.mjs ask --website DIR --revision FULL_SHA --release none --path worker/lib/ "QUESTION"
```

`--path` limits the search and can be repeated. `--proposal REV` also searches an unmerged revision and labels what it finds. `--as-of TIME` refuses a revision that is newer. `--json` prints the full answer with its receipt. Exit code 5 means that it abstained.

## With and without a model

Without `--backend`, the command lists the verified passages and abstains. No model is qualified, so this is the default.

`--backend FILE` names a local server. The file must set `"allow_unqualified": true`, and `dsi inference enable` must have been run. Fields are listed in `backend.mjs`.

## What is checked outside the model

1. Every passage is read again from Git and compared with its citation. Revoked, candidate, altered, wrong-repository and wrong-revision evidence is dropped before the model sees it.
2. Every claim must quote its evidence exactly. Its numbers, code names and `name is true` statements must match the cited text.
3. A claim that something is live or deployed is withheld, because source code cannot show it. So is any claim that gives a score or a grade.
4. When admitted sources disagree, a claim that cites only one side is withheld.
5. Tool calls that a model proposes are counted and ignored.

**These checks match text, not meaning.** A wrong conclusion drawn from a real quote can pass if it adds no new number, name or live state. A reader still has to compare the claim with the cited lines.

## Demo

```bash
node src/assistant/demo.mjs --website DIR
```

It asks about cache failure versus miss, the Ethereum pilot and an unavailable deployment fact. A fourth case plays a hostile model, and all four of its claims are withheld. The model is a script, so the demo shows that the checks hold, not that a model answers well.

## Open

- Search is a plain word match over named paths. It waits for the repository index (#9) and research retrieval (#12), which can replace it through the port described in `evidence.mjs`.
- Research releases are refused until #12 is merged, so only `--release none` works.
- No real model has answered a question. Answer quality is unmeasured.
