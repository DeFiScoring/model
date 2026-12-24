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
3. A claim that mentions a live or deployed state is withheld, because source code cannot show it. Only a plain denial such as "is not live" passes. Any claim that mentions a score, grade, rating or probability is withheld too, even a harmless one.
4. When admitted sources disagree, a claim that cites only one side is withheld.
5. A request carries the highest classification of its passages. A research passage has the access class of its record, and is `restricted` when that class is missing or unknown. The built-in policy allows public text only, so other research is refused until a person approves a policy for it.
6. Tool calls that a model proposes are counted and ignored.

**These checks match text, not meaning.** A wrong conclusion drawn from a real quote can pass if it adds no new number, name or live state. A reader still has to compare the claim with the cited lines.

## Research

A release is named `GENERATION:MANIFEST_SHA256`, so an answer pins the research that it read. Superseded, rejected and suspicious findings are left out and listed as gaps. A document is resolved again before the model sees it, so a passage withdrawn in the meantime is dropped.

## Demo

```bash
node src/assistant/demo.mjs --website DIR
```

It asks about cache failure versus miss, the Ethereum pilot and an unavailable deployment fact. A fourth case plays a hostile model, and all four of its claims are withheld. The model is a script, so the demo shows that the checks hold, not that a model answers well.

## Open

- **The command still uses a plain word search over named paths.** `retrieval.mjs` connects the code index (#9) and released research (#12), but neither is merged. The command also needs the evaluation exclusion list from #4, because the retriever returns nothing without one. Until then only `--release none` works.
- `retrieval.mjs` was tried by hand on 2026-12-24 with both unmerged branches and the website at its pinned commit. All citations were verified. An off-topic question and an unpinned release were refused. The best passage for one question about the as-of cache was not found, so ranking on real code still needs work in #12.
- No real model has answered a question. Answer quality is unmeasured.
