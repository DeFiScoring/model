# Offline risk explanation and reader evaluation

[Specialist profiles #216](https://github.com/DeFiScoring/model/issues/216) · [Calculation binding #291](https://github.com/DeFiScoring/model/issues/291)

## Reading an admitted answer

Use `explanation.explain(packet, current_digest=pin, audience=level)` on a guarded specialist answer. The host supplies `pin` from its current admitted view of the answer, independently of the object being displayed, and rechecks evidence rights before use. After a correction, the host selects the replacement digest. If current standing or revocation status is unavailable, the host withholds the view. A digest supplied by the packet, a model or a cached export cannot establish current standing.

The three levels keep the same claim text, exact field values, units, source identities, marks, cutoff, limitations and escalation status.

| Level | Reading aid |
|---|---|
| Beginner | Plain descriptions of observed, calculated, simulated and estimated claims, alongside their exact values |
| Professional | Source quotations and evidence identifiers for checking the scope of each claim |
| Institutional | The same quotations with the request, receipt, engine, output and scenario digests used for reconciliation |

The view labels contested or pending-review claims and preserves abstentions and tool warnings. The institution view includes the immutable source revision. Audience guides add context without another model call or financial calculation. The renderer is intended for offline research.

## Reproduce the public controls

Run from `native/python` with the locked Python environment, the reviewed installed Rust authority and domain-tool executables, and network access disabled.

```bash
export PYTHONPATH=.:tests
export DSI_AUTHORITY_BIN=/absolute/path/to/dsi-authority
export DSI_DOMAIN_TOOLS_BIN=/absolute/path/to/dsi-domain-tools
python -m pytest -q tests/specialists/profiles/test_explanation.py
```

The controlled template arm reads preselected fields from exact Rust results. The commentary arm receives the same inputs and has its scripted sentences checked by the existing specialist guard. Compare field path, exact value, unit, evidence mark and receipt identity. The public cases contain these expectations.

| Case | Expected reading | Must be withheld or preserved |
|---|---|---|
| Collateral and debt | A debt of 6 synthetic units is less than collateral of 9 in the same unit | Reversing the quantities is unsupported |
| Contemplated swap | The deterministic scenario returns 90 raw token units | A claim of 91 units is withheld and the figure stays hypothetical |
| Stale oracle | The feed age is 7,200 seconds and the reading is stale | An unqualified price is withheld |
| Same-cutoff debt correction | The host selects the replacement answer with 6,100 synthetic USD | The answer reporting 6,000 is refused at the new digest |
| Governance source disagreement | A statement remains attributed to the record with a conflicting source | The need for a reader to inspect the disagreement survives every level |
| Missing evidence | The assistant abstains at the requested cutoff | No value or verified claim is displayed |

The scripted responses test the evidence boundary. Their acceptance rates measure the test fixtures, and their timings measure the local software. [Dated review #369](https://github.com/DeFiScoring/model/pull/369) owns the broader exposure bridge and its correction history. [Controlled commentary #387](https://github.com/DeFiScoring/model/pull/387) owns the commercial comparison, pilot accounting and payment evidence.

To reproduce the three reading views and time rendering separately from inference, run this from `native/python` with `PYTHONPATH=.:tests`. This public fixture supplies its own pin for testing only.

```python
from statistics import median
from time import perf_counter

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.specialists.profiles.explanation import explain
from specialists.profiles.test_explanation import AUDIENCES, debt_packet, pin

packet = debt_packet()
for audience in AUDIENCES:
    samples = []
    for _ in range(7):
        start = perf_counter()
        for _ in range(50):
            view = explain(packet, current_digest=pin(packet), audience=audience)
        samples.append((perf_counter() - start) * 1000 / 50)
    assert view["claims"] == packet["claims"]
    print(audience, round(median(samples), 3), len(view["text"].split()), digest(view))
    print(view["text"])
```

Measured on Python 3.12.14 in the shared test environment. The time covers checking and rendering an existing packet.

| Audience | Median milliseconds per view | Words, including labels and provenance | View digest |
|---|---:|---:|---|
| Beginner | 0.215 | 108 | `2eaa0e6bfe468cf23b35197e00a04ce8de856666b19e0053b28779aca03a49c8` |
| Professional | 0.220 | 104 | `75932dcd0f7635114e374fc8be4842bf90379312adaf21737a3e7952110eab1b` |
| Institutional | 0.236 | 129 | `40d105c58b77f26a4790ec1bc327773341aecb32ce2f371c204c1bcf197147d5` |

## Human comprehension study protocol

1. **Approve and freeze the study.** Obtain separate pilot approval and confirm the intended data use and publication scope. Obtain informed participant consent before enrollment. Use invented protocols, anonymous participant codes, no wallet links and no customer records. State the purpose, tasks, retention window and withdrawal process before enrollment. Freeze the prompts, two arms, model and template versions, fact ledger, cutoff, proof digests, scorer rubric, exclusions and assignment seed in a reviewed manifest. Keep participant records and independent holdout keys outside Git and outside the assistant runtime.
2. **Recruit by reader experience.** Record self-reported experience before assignment. Use beginner, professional and institutional groups for descriptive usability testing. Analyze groups separately and report group size and exclusions. Fix recruitment targets and the stopping rule before seeing outcomes. Determine a confirmatory sample from the primary metric's paired variance and the minimum meaningful difference in a separate preregistration.
3. **Pair and counterbalance.** Within each group, show the deterministic and commentary arms at the same reading level with the same cutoff, approved information budget, references and access to clarification. Randomly assign arm order and matched scenario variants so the same participant does not reread the same answer. Keep the references and exact quantities available in both arms. Omit the arm label. Exclude reviewed answer keys from the generation context.
4. **Probe the evidence boundary.** Ask readers to restate a quantity and unit, identify the time and supporting field, distinguish observed, calculated, hypothetical and estimated claims, identify the strongest unresolved uncertainty and locate the controlling citation. After a synthetic correction, ask which value and version can be used. Add matched cases for concentration, liquidation, governance powers and the scope of a smart-contract review. Include at least one case where abstention is correct.
5. **Score independently.** Before collection, fix acceptable answers and participant-level scoring rules. The primary metric is the per-participant share of correct answers on the exact quantity, unit, cutoff, basis and correction probes. Record unanswered scheduled probes separately and include them in the primary denominator. Two reviewers who do not know the arm independently score each answer, then reconcile disagreements. Report per-tier paired differences and participant-clustered uncertainty intervals. Report completion time, unsupported certainty, wrong-unit, wrong-citation and superseded-value errors separately. A verified unsupported figure, action instruction or superseded value is a factuality failure even when readers find the wording easy.
6. **Keep the decision separate.** Save a redacted study flow and aggregate results after review and the agreed withdrawal interval. Synthetic controls supply engineering evidence. The human protocol remains unrun until consent, review and separate approval are in place.
