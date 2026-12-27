# Specialist profiles (#216)

Ten versioned profiles for DeFi work on one approved local model. A profile is a set of rules for one job, and not a trained model. **No profile and no model is qualified.** Every result says `unqualified` and `research_only`, and its receipt is never better than `incomplete`.

```bash
dsi-intelligence specialists list
dsi-intelligence specialists show risk-explanation
dsi-intelligence specialists demo
```

The demo is synthetic: the model is a script and the tools give fixed answers. It shows that the rules hold, not that a model answers well.

| Profile | Job | Deterministic tools it needs |
|---|---|---|
| `protocol-intelligence` | How one deployed version of a protocol works | none |
| `cross-chain-reasoning` | Events, finality and messages across chains | `chain.finality.status`, `chain.message.lifecycle` (optional) |
| `contract-assurance` | What reviewed sources say about controls, upgrades and audit scope | `assurance.register` (optional) |
| `oracle-integrity` | Freshness, disagreement and common origin of feeds | `oracle.freshness`, `oracle.comparison` |
| `risk-explanation` | Explains computed account, exposure and price figures | `finance.account.health`, `finance.liquidation.price`, `risk.exposure` |
| `liquidity-liquidation` | Explains simulated depth and cascades | `risk.liquidity.impact`, `risk.cascade` |
| `systemic-stress` | Explains simulated contagion | `risk.contagion`, `risk.scenario.comparison` |
| `anomaly-incident` | Why a detector raised a family, and incident timelines | `anomaly.classify` |
| `scenario-forecasting` | Explains research estimates with interval and baseline | `lab.experiment.summary` |
| `research-synthesis` | Combines independent research and shows disagreement | none |

## Files

| File | Job |
|---|---|
| `profiles.v1.json` | The profiles: role, task families, claim types, tools, evidence rules, criteria |
| `catalog.py` | Checks that file. A profile that qualifies itself or sets its own pass mark is refused |
| `packet.py` | Chooses the evidence and names what it leaves out |
| `tools.py` | The port to the deterministic tools and the check of their receipts |
| `guards.py` | What a specialist must not say |
| `run.py` | `run_specialist()` and `review_specialist()` |
| `demo.py`, `command.py` | The synthetic demo and the command |

A changed profile needs a new version. `tests/specialists/profiles/profile-lock.json` holds the digest of each one.

## How a task runs

`await run_specialist(task, evidence=…, port=…, tools=…, infer=…, ctx=…)`. The fields are in its docstring.

1. The task names one profile, one task family, the subject (protocol, version, chains, deployment) and an as-of time. A family or a tool of another specialist is refused.
2. Evidence is left out, with a reason, when it is about another chain, version or deployment, was not known at the as-of time, was reorganized away, is above the stated access class, comes from evaluation files, or reads like an instruction.
3. The caller chooses the tool requests. **A model never chooses a tool or an input.** A receipt has to match its request and its output digest, and hold no floating-point number.
4. Too few independent sources, a missing chain or a missing required result ends in an abstention before a model is asked.
5. `ask()` of the [assistant](../../assistant/README.md) asks the model through the existing gateway and checks each claim against its quote.
6. Each claim has a type. `guards.py` withholds a claim of a type that the family does not have, advice, a weakness that no reviewed source reports, a forecast told as a fact, the blame of people, and a figure that differs from the tool result.
7. Doubts are derived from the evidence, for example `single_origin` or `sources_disagree`. **The model is never asked how sure it is.** They decide whether a person has to look.

`review_specialist()` applies signed decisions of people about single claims. It settles claims and qualifies nothing.

## Criteria

Each profile lists what an evaluation has to measure, always with a comparison against the same task without a model at an equal budget. All thresholds are `null`. The independent evaluator (#220) sets them, and this package does not read its cases or answers.

## Open

- **The Rust tools are not connected.** The port expects the bridge of #214. Its method names and receipt form can still change.
- No real model has run. That needs, for one exact model: an accepted licence, approved weights with a digest, a host with enough memory, a registry entry (#210) and an independent evaluation (#220).
- No approved research export exists, so no profile has seen real evidence.
- `about` (chain, version, finality, origin) comes from the caller. This package checks that it fits the task and cannot check that it is true.
- The word lists in `guards.py` are incomplete. A careful paraphrase passes them and goes to a reader as `needs_review`.
- Fine-tuning is not started. It would need approved training data, an authorization and a measured gain over these profiles (#221).

Rollback: revert the merge commit. Nothing outside this folder uses it.
