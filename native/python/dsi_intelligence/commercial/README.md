# Paid review evaluation audit

This offline validator uses the four-arm design in the product evaluation
proposal and checks the product price fixture at website commit
`bcb131c508949493b787e931688a3d2dcaf82f7f`. It does not import either the website
billing code or the internal DSI economics model.

Freeze and digest a plan with six strata and twenty held-out cases per stratum,
the incident and regression groups, evidence and deterministic reference digests,
the four model configurations, approved adjudicators, the scorer and the tariff
revision. Each result binds exactly one case and arm to that plan. Include every
material annotated numeric assertion as an exact integer, unit, reference field
and receipt digest. Warnings have explicit identifiers. The audit derives missing
warnings and altered assertions from the frozen references, then checks the
independent verdict and delivery outcome. It tracks unrun arms explicitly.
`compare_settings` validates that equal spending and ordinary settings use the
same cases, arm identities and evidence.

Untrusted, estimated or unobserved usage is nonbillable. Input counts include
recorded cached input, and output counts include recorded reasoning. Receipt
replay checks quote, reservation, usage settlement, reversal and statement in
integer nano-USD. Provider neurons, provider cost, customer tariff and observed
review time have separate fields. Aggregate first and retain sub-micro-dollar
residuals. An interrupted attempt is visible and blocks an audit decision until
reconciled. Duplicate receipts and charges are errors. A failed AI route must
preserve the base report, fall back to the template and have no customer debit.

The quality criterion is an eligible-subset improvement of five percentage
points with a paired incident bootstrap interval above zero. Observed human
review time has a separate fifteen percent criterion. Simulated review times
cannot satisfy it. The audit emits evidence about a study and cannot open a
commercial route. The product pilot owners supply independent judgments,
verified provider settlement evidence and the approved quality decision.

Run the original synthetic fixture using:

```sh
cd native/python
uv run --frozen pytest -q tests/commercial/test_paid_ai.py
```

At the fixture tariffs, three 2,000/350-token smaller calls and one 3,000/450-token
larger call reconcile to 2,902,500 nano-USD. Splitting the total once produces
2,902 whole micro-USD with 500 nano-USD residue. Rollback removes the advisory
validator. The product keeps its existing authoritative report and permissions.

### Controlled commentary comparison

The #329 rehearsal uses 120 synthetic cases across the six frozen strata, each with a template, smaller, larger and panel result under two budget settings. The arms are authored stand-ins for the study protocol. Their fixed outputs, adjudications, timings and usage prove that the scorer can distinguish them. They supply no measured model quality, qualified commercial performance or human time savings.

A frozen insight inventory maps each decision-relevant observation to its exact receipt. The independent judgment identifies every commentary assertion, checks its evidence and records whether it adds useful information. Only a supported, necessary insight absent from the matched template counts as incremental information. The audit reports coverage, supported facts, redundant or unnecessary assertions, rejected evidence and the support denominator. A repeated observation cannot earn a second benefit. Unknown provider usage remains nonbillable and cannot qualify a completed paid route. Failed delivery preserves the template and creates no settlement, even if a reversal would make the net charge zero.

In the designed comparison the smaller arm adds useful information on 60 of 120 cases. The larger arm and panel each add it on 120 of 120 cases. The larger stand-in repeats 120 assertions and the panel stand-in repeats none. That difference is deliberate fixture input. It cannot authorize the panel. Keep paired quality against the best single arm separate from the 15 percent human review-time criterion. The paired interval resamples incidents within each stratum and compares each draw to its better single arm. Only independently observed human timings can contribute to the human criterion.

Use `uv run --offline --frozen pytest -q tests/commercial/test_paid_ai.py` to validate coverage, usage and the exact tariff arithmetic. The controlled comparison includes staged support observations and the known 2,902,500 nano-USD panel arithmetic. Carry independently verified provider expense into the [pilot contribution protocol](pilot.md) using the exact unit. Product owns any allowed study, prices, live provider reconciliation and customer controls. [Metering #857](https://github.com/DeFiScoring/website/issues/857) · [Evaluation design #866](https://github.com/DeFiScoring/website/issues/866).
