# Task routing and hosted escalation (#29)

```bash
node src/cli/dsi.mjs route --kind code
```

This explains which route a task would take. Exit code 5 means abstain. **Every model route abstains today, because no model is qualified.** `policy.v1.json` is a proposal: its candidates come from the shortlist in `benchmarks/hardware`, not from test results.

## How a route is chosen

1. An installed deterministic tool wins. Financial mathematics has only a tool route, so no model computes a figure.
2. Otherwise the qualified local model with the lowest measured cost per accepted task wins.
3. Each route is checked for rights, risk, registration, revocation, digest, qualification and its expiry, context, memory, needed features and latency. A task with a latency limit refuses a model whose latency was never measured. The answer lists the first gate that failed for each route.
4. An independent review must come from another model family than the author.
5. No route means abstain. A hosted model is never considered here.

## One task, several steps

`climb()` in `ladder.mjs` works through the routes under one budget of tokens and time:

deterministic tool → cheapest qualified model → next qualified model → independent review → abstain

- A clear "not found" from a tool is final. Only a tool that does not cover the question hands it on.
- A step without a token count is charged in full. The budget covers the whole task, so more steps never spend more.
- When a review is required and no reviewer of another family exists, the model does not run at all.
- A review without objection still leaves the answer to a person.

An alias such as `latest` is refused. So is a policy or qualification older than one already used, when the caller passes the newest version it has seen.

## Hosted escalation

`hosted.mjs` is a stub with three locks: it is off by default, it needs a person's approval of the exact transfer, and it refuses any transport that is not marked as a stub. The approval covers destination, model, payload hash, purpose, terms, expiry, token cap, cash cap and policy. Changing any of them voids it, and it works once. Embeddings follow the same rule.

The payload scan refuses common secrets and personal details. It cannot recognize every private fact, so a person still has to read the payload.

## Comparing ways of working

`compare.mjs` pairs two arms on the same development cases with equal budgets. `runTeam` gives two reviewers and an adjudicator the budget of one solo worker, and records which step produced the final answer.

`recommend` proposes a change only with measured results from at least 30 cases, a gain of 5 points at p ≤ 0.05, and no more review time per accepted task. These limits are first proposals for a person to confirm. It never edits the policy. Each recommendation names the policy to go back to and what triggers that.

## Open

- `climb()` is not connected to a command. `dsi ask` has the same order for its tool and its one local model, but no second model to try.
- No comparison has been run with a real model. The tests use synthetic rows, and the code marks such results as synthetic and keeps the current policy.
- Embedding and reranking have no candidate yet.
- The one-use record for approvals lives in memory. It has to become durable before any real transport is considered.
