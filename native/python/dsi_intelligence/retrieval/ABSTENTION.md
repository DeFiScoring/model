# How abstention is tested ([#213](https://github.com/DeFiScoring/model/issues/213))

The retriever answered 4 of 11 unseen questions that its sources do not answer. This file says how a change of that is measured. The rules here were written before the sealed set was opened.

## Sets

| Set | Use |
|---|---|
| `independent.v1.json`, both halves | Spent. Development only |
| Set A, `support-development.v1.json` | New, by an author who had not seen the retriever. Development only |
| Set B, `support-opened.v1.json` | New, by a second such author, about another invented world. Sealed: opened once, after the code, the settings and the gate were committed (`cba7e74`). Spent now |
| The set of the evaluator (#118, Session 06) | Not made here and not readable from this code. It decides about acceptance |

Set B is a check on the author of the rules. It does not replace the evaluator: the same programme ordered it, and all text is invented.

SHA-256 of the sealed set B: `15c17adb2556498dffff4b44e84528d66cd1e5e7c4b940c3f0950b1ed0213440`.

**Frozen before it was opened**: `demands.py` and the retriever as committed, `demands: true`, `demand_coverage: 0.35`, k = 5, and the gate below. 0.30 did better on set A and lost three required refusals of the older sets, so 0.35 was taken.

## Measures

`bench/support.py` computes them. Every setting gets the same questions, passages, question time and k = 5.

- An abstention counts as right when nothing in the set answers the question. For two questions in one, the unanswered part must not be called supported.
- **Abstention recall**: share of the unanswerable questions that were refused. **Abstention precision**: share of the refusals that were right.
- **Answered correctly**: share of the answerable questions for which an expected passage is called support.
- **False-answer rate**: share of the unanswerable questions that got an answer. **Coverage**: share of all questions that got one. **Answer accuracy**: share of the given answers in which an expected passage is called support. Read these with the recall: refusing everything has recall 1.00 and answers nothing.
- Invalid citations, query p95 and peak memory.

## Gate

`GATE` in `bench/support.py`. A rule stays off by default when set B misses one of its numbers, or when an existing required control fails. No rule and no number is changed because of a result on set B. After it was opened, set B is spent as well.

## Result: the gate is missed, so the rules stay off

`dsi-intelligence retrieval support [--rows]` repeats every number. 45 of the 90 questions of each set have an answer and 45 do not.

| | Set A, off | Set A, on | **Set B, off** | **Set B, on** | Gate |
|---|---|---|---|---|---|
| Unanswerable, but answered | 27/45 | 15/45 | **30/45** | **19/45** | |
| Abstention recall | 0.40 | 0.67 | 0.33 | **0.58, missed** | 0.85 |
| Abstention precision | 0.50 | 0.68 | 0.54 | 0.76 | 0.75 |
| Answerable, but refused | 18/45 | 14/45 | 13/45 | 8/45 | |
| Answered correctly | 0.60 | 0.64 | 0.67 | 0.73 | 0.65 |
| Invalid citations | 0/281 | 0/236 | 0/321 | 0/301 | 0 |
| Query p95 | 3 ms | 8 ms | 6 ms | 21 ms | |

- **Set B says that the rules help and are not enough.** 19 of 45 questions without an answer still get one. Nobody should rely on a refusal of this retriever.
- Worst on set B with the rules on: an unstated property (4 of 5 answered), a false premise (3 of 4) and a property of another thing (3 of 5, against 1 of 5 without the rules). The last one got worse because fewer shared words are required when the rules are on.
- The rules passed the gate on neither set. The code was frozen anyway, because more rules for set A would have fitted its wording.
- The hashed arm changes no answer on either set and costs time.
- Times are from one run on a shared machine. Words cannot tell that "it was rejected" contradicts "why was it switched". That needs a local model that compares a claim with a passage, and a model needs an approved artifact first.

## Can a threshold reach the gate? No

27 December 2026. Both sets are spent, so this is development evidence only. `dsi-intelligence retrieval calibrate [--rows]` repeats it: 20 settings (the demands on or off, 5 shares of words, 2 weights for unknown words). It chooses a setting on one invented world and measures it on the other. The choice takes the smallest total distance to all numbers of the gate, never the recall alone.

| Measured on | Set A, chosen on B | Set B, chosen on A | Gate |
|---|---|---|---|
| Abstention recall | 0.67 | 0.58 | 0.85 |
| False-answer rate | 0.33 | 0.42 | |
| Coverage | 0.51 | 0.62 | |
| Answer accuracy | 0.63 | 0.59 | |
| Answered correctly | 0.64 | 0.73 | 0.65 |
| Abstention precision | 0.68 | 0.76 | 0.75 |
| **Answered correctly at a recall of 0.85 or more, best of all settings** | **0.38** | **0.18** | 0.65 |

- Both choices are the setting that was frozen before. No better one exists among the 20.
- The last row is the price of the recall alone. Even with knowledge of the answers, a threshold that refuses enough also refuses most questions that have an answer. **So the rules stay off, and no threshold was changed.**
- A small trained scorer over 20 features of words, names, numbers and demands did no better: trained on one world, it had recall 0.76 to 0.89 on the other and answered 0.18 to 0.36 correctly. It was an experiment outside of this repository and is not part of the code.
- The first version of the choice counted the missed numbers. On set A it took a setting without the demands, which answered 80% of the unanswerable questions of set B. The distance replaced it after that was seen.
- What is missing is a judgement whether a passage states the answer. `min_rerank` is the port for a local model that gives one. It needs an approved model (Session 01), then a threshold from development data, a commit that freezes it, and a new sealed set. Nothing here changed the retriever, so no new sealed set was used up.

## For the evaluator

An independent set should have at least 40 answerable and 40 unanswerable questions, so that one question moves a rate by no more than 2.5 points. The kinds that failed here are worth covering: an unstated property of the right thing, a property of another thing, version or date, a missing reason, amount or name, a false premise, and two questions of which one has an answer. Its questions and answers must not enter this repository before they are spent.
