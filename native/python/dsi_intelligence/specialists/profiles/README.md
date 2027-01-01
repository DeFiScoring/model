# Specialist profiles (#216)

Ten versioned profiles for DeFi work on one approved local model. A profile is a set of rules for one job, and not a trained model. **No profile and no model is qualified.** Every result says `unqualified` and `research_only`, and its receipt is never better than `incomplete`.

```bash
dsi-intelligence specialists list
dsi-intelligence specialists show risk-explanation
dsi-intelligence specialists demo
```

The demo is synthetic: the model is a script and the tools give fixed answers. It shows that the rules hold, not that a model answers well.

| Profile | Job | Deterministic tools. `profiles.v1.json` has the full list |
|---|---|---|
| `protocol-intelligence` | How one deployed version of a protocol works | none |
| `cross-chain-reasoning` | Events, finality and messages across chains | one of `chain.finality`, `chain.replay`, `chain.completeness` for finality. `bridge.reconcile`, `chain.providers` (optional) |
| `contract-assurance` | What reviewed sources say about controls, upgrades and audit scope | `assurance.claim`, `assurance.gaps`, `governance.timelock`, `governance.exit_window` (optional) |
| `oracle-integrity` | Freshness, disagreement and common origin of feeds | `oracle.reading` or `oracle.composed`. For disagreement also `chain.providers` |
| `risk-explanation` | Explains computed account, exposure and price figures | one of the account methods of Aave, Compound III and Morpho, or one of `exposure.*` |
| `liquidity-liquidation` | Explains simulated depth and cascades | one of `liquidity.depth`, `liquidity.constant_product`, `liquidity.stable_swap`, `stress.forced_selling`, `stress.liquidation_cascade` |
| `systemic-stress` | Explains simulated contagion | one of `stress.*` or `exposure.factor_loss` |
| `anomaly-incident` | Why a detector raised a family, and incident timelines | `anomaly.classify`, which is no Rust method |
| `scenario-forecasting` | Explains research estimates with interval, and with their baseline or the number of tries | `lab.experiment.summary` or `lab.factor.summary` of the [lab](../quant_lab/README.md) |
| `research-synthesis` | Combines independent research and shows disagreement | none |

## Files

| File | Job |
|---|---|
| `profiles.v1.json` | The profiles: role, task families, claim types, tools, evidence rules, criteria |
| `catalog.py` | Checks that file. A profile that qualifies itself or sets its own pass mark is refused |
| `packet.py` | Chooses the evidence and names what it leaves out |
| `tools.py` | The port to the deterministic tools and the check of their receipts |
| `rust.py` | Connects the Rust program of [#214](../../domain_tools/README.md) to that port |
| `guards.py` | What a specialist must not say |
| `run.py` | `run_specialist()` and `review_specialist()` |
| `demo.py`, `command.py` | The synthetic demo and the command |

A changed profile needs a new version. `tests/specialists/profiles/profile-lock.json` holds the digest of each one.

## How a task runs

`await run_specialist(task, evidence=…, port=…, tools=…, infer=…, ctx=…)`. The fields are in its docstring.

1. The task names one profile, one task family, the subject (protocol, version, chains, deployment) and an as-of time. A family or a tool of another specialist is refused.
2. Evidence is left out, with a reason, when it is about another chain, version or deployment, was not known at the as-of time, was reorganized away, is above the stated access class, comes from evaluation files, or reads like an instruction.
3. The caller chooses the tool requests. **A model never chooses a tool or an input.** A receipt has to match its request and its output digest, and hold no floating-point number.
   A family that needs a tool needs one of its methods, because each protocol has its own.
4. Too few independent sources, a missing chain or a missing required result ends in an abstention before a model is asked.
5. `ask()` of the [assistant](../../assistant/README.md) asks the model through the existing gateway and checks each claim against its quote.
6. Each claim has a type. `guards.py` withholds a claim of a type that the family does not have, advice, a weakness that no reviewed source reports, a forecast told as a fact, the blame of people, and a figure that differs from the tool result.
7. Doubts are derived from the evidence, for example `single_origin` or `sources_disagree`. **The model is never asked how sure it is.** They decide whether a person has to look.

Each shown claim has a `mark` that says what stands behind it. It follows from the evidence that the claim cites, never from the model (`marks.py`):

| Mark | Meaning |
|---|---|
| `observed` | Read in a cited record or document. That does not make the document right |
| `calculated` | A deterministic tool calculated it from admitted records |
| `simulated` | What a tool found for an assumed case. It did not happen |
| `estimated` | A statistical method or a detector inferred it |

Beside several origins the more doubtful one counts. A claim whose own words say another mark, such as an "actual" loss in a simulation or an "estimated" balance of a replay, is withheld, unless its quote uses the same word. So is a claim that mixes a simulation with an estimate, and one from a method that `marks.py` does not place. The words are a fixed list, so a paraphrase can pass, but it still carries the right mark. `basis` inside `calculation` is something else: it says whether the inputs of the tool were observed or assumed.

`review_specialist()` applies signed decisions of people about single claims. It settles claims and qualifies nothing.

## With the Rust tools

```python
client = connect("/path/to/domain-tools.json", role="quant-researcher")
tools = rust_tools(client, admitted={e.digest: e for e in inputs}, max_age_seconds=3600, synthetic=False)
```

- `admitted` holds the records of the inputs that the host has admitted. A request that names another digest is refused.
- `partial` stays partial. The model reads what is missing, a claim that does not say so is withheld, the receipt is `failed`, and a person has to look. A partial result still counts as an answer, because "the price is stale" is one.
- `assurance.claim` says in `completeness` what was compared and what nobody recorded (#230). It is `partial` while a part is missing, also when its state is `applies`. The tool is not told about withdrawn sources, and its notes say so.
- An assumed input makes a scenario, and a claim has to call it one.
- A result from a block that is not final gives the doubt `not_finalized`, and so does a replay that was read beyond the finalized block. A person has to look.
- Numbers in units and assumptions are not results. A claim cannot use them as figures.
- A result above 200 lines or 12,000 characters is refused and never cut.
- The whole Rust receipt is kept in `tool_receipts[].origin`.

## Incidents from record to sentence

`tests/specialists/scenarios/` follows six made-up incidents (#270) through the real Rust programs to the shown claims: a reorganization, a missing block, providers that disagree with a mirror among them, a price that stops, a pool that loses depth, and an upgrade after a review. In each one the script says a careful and a careless sentence, and only the careful one is shown. Each one has a quiet twin that gets a full answer. For the review that needs every part recorded on both sides.

`test_two_incidents.py` puts two incidents into one question, in both orders: a replaced block beside a missing one, and a stopped price beside providers that disagree. The answer has to name both doubts. When one incident is cured, the doubt of the other one has to stay.

`test_timeline.py` sends one history through chain replay, price freshness, provider comparison, lending risk, liquidity and contract assurance. A liquidation whose block is replaced gives no risk figure until the new block is final. The anomaly shadow monitor of #229 runs its own seeded replay.

A result that feeds a later calculation goes through `handover()` (`handover.py`). The whole upstream receipt identifies the evidence, including its original cutoff, block and finality. `bind_inputs()` checks every linked field against its slot in the next question and records that link in the new evidence digest. Incomplete results cannot feed a calculation, and simulated or estimated results enter as assumptions. The six cases and their expected cross-system outcomes are recorded in the [incident rehearsal guide](INCIDENT-HANDOVER.md).

## Criteria

Each profile lists what an evaluation has to measure, always with a comparison against the same task without a model at an equal budget. All thresholds are `null`. The independent evaluator (#220) sets them, and this package does not read its cases or answers.

## Open

- No Rust method compares two price feeds, and none compares two scenarios. The specialist gets both results and may name both. It cannot state a difference that no tool has calculated.
- `anomaly.classify` has no program behind it yet.
- No real model has run. That needs, for one exact model: an accepted licence, approved weights with a digest, a host with enough memory, a registry entry (#210) and an independent evaluation (#220).
- No approved research export exists, so no profile has seen real evidence.
- `about` (chain, version, finality, origin) comes from the caller. This package checks that it fits the task and cannot check that it is true.
- The word lists in `guards.py` are incomplete. A careful paraphrase passes them and goes to a reader as `needs_review`.
- Fine-tuning is not started. It would need approved training data, an authorization and a measured gain over these profiles (#221).

Rollback: revert the merge commit. Nothing outside this folder uses it.
