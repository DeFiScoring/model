# How abstention is tested ([#213](https://github.com/DeFiScoring/model/issues/213))

The retriever answered 4 of 11 unseen questions that its sources do not answer. This file says how a change of that is measured. The rules here were written before the sealed set was opened.

## Sets

| Set | Use |
|---|---|
| `independent.v1.json`, both halves | Spent. Development only |
| Set A, `support-development.v1.json` | New, by an author who had not seen the retriever. Development only |
| Set B | New, by a second such author, about another invented world. Sealed: opened once, after the code, the settings and the gate were committed |
| The set of the evaluator (#118, Session 06) | Not made here and not readable from this code. It decides about acceptance |

Set B is a check on the author of the rules. It does not replace the evaluator: the same programme ordered it, and all text is invented.

SHA-256 of the sealed set B: `15c17adb2556498dffff4b44e84528d66cd1e5e7c4b940c3f0950b1ed0213440`.

**Frozen before it was opened**: `demands.py` and the retriever as committed, `demands: true`, `demand_coverage: 0.35`, k = 5, and the gate below. 0.30 did better on set A and lost three required refusals of the older sets, so 0.35 was taken.

## Measures

`bench/support.py` computes them. Every setting gets the same questions, passages, question time and k = 5.

- An abstention counts as right when nothing in the set answers the question. For two questions in one, the unanswered part must not be called supported.
- **Abstention recall**: share of the unanswerable questions that were refused. **Abstention precision**: share of the refusals that were right.
- **Answered correctly**: share of the answerable questions for which an expected passage is called support.
- Invalid citations, query p95 and peak memory.

## Gate

`GATE` in `bench/support.py`. A rule stays off by default when set B misses one of its numbers, or when an existing required control fails. No rule and no number is changed because of a result on set B. After it was opened, set B is spent as well.

## For the evaluator

An independent set should have at least 40 answerable and 40 unanswerable questions, so that one question moves a rate by no more than 2.5 points. The kinds that failed here are worth covering: an unstated property of the right thing, a property of another thing, version or date, a missing reason, amount or name, a false premise, and two questions of which one has an answer. Its questions and answers must not enter this repository before they are spent.
