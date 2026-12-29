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
