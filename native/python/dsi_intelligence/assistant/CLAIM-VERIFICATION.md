# Bounded citation verification

`dsi-intelligence ask --verify-claims` enables the bounded verifier for both direct and routed answers. Python callers can use `ask(..., claim_verification=True)`. It rechecks admission, citations and the pinned research release after inference. The verifier parses a deliberately small set of statements about protocol audits, council members, controls, oracle providers and financial quantities. It binds the parsed subject, version, chain, deployment, scenario, relation, polarity and effective date to a single cited statement for each clause. Each supplied citation must support a clause. Unrecognized syntax, unsupported clauses, incomplete responses, lost rights and qualified source statements result in abstention. When current admitted sources disagree, the decision carries the available citation spans and a warning. A source publication known only after the requested time cannot support a historical claim.

The decision distinguishes `supported`, `contradicted` and `insufficient_evidence`. Span offsets are UTF-16 offsets relative to the admitted passage. The assistant still applies the existing default human-review requirement for accepted claims. Free-text financial values need a checked calculation field, exposed through the specialist path described in `../specialists/profiles/CALCULATIONS.md`.

An explicitly named chain or protocol version in the question also constrains the claim. A dated historical citation can support the same dated assertion. Competing oracle providers for the same scope are preserved as a disagreement, even when only one is cited. An unsupported clause does not hide a contradiction in another clause. Rejection metadata carries the classification, reason and admitted evidence spans. Parsed values from the withheld claim stay out of the answer.

`run_specialist(..., verify_source_claims=True)` applies the same bounded check to source statements, chain state and reported findings. Its financial calculation claims continue to use the receipt field validator. An explicit disagreement keeps the existing two-source requirement and escalation behavior.

The prompt planner requires its selected evidence for each available question part. If a required citation cannot be verified before packing, the assistant abstains before dispatching inference.

## Reproduction

Run in `native/python` with the locked runtime and the repository fixtures.

```sh
uv run --locked --no-sync pytest -q tests/assistant/test_claim_verification.py
uv run --locked --no-sync dsi-intelligence retrieval calibrate
PYTHONPATH=tests uv run --locked --no-sync python -m tests.assistant.bench_verification
```

The paired study uses both exposed #284 corpora with the same revision, question dates, k=5 and candidate passage selection. Labels are used only by scoring. It reports answerable coverage, abstention recall and precision, false answers, correct answers, citation validity and p95. The deterministic arms have no provider expenditure. Time per correct answer is reported when an arm gives a correct answer. The study treats citation identification as the public expected signal and does not establish financial correctness on fresh cases. See #220 for separately prepared evaluation.

The strict arm refused every proposed answer in both disclosed corpora and missed the coverage gate. The same command runs separate synthetic statement controls to measure utility within the bounded grammar, with auditable reasons for support and refusal. These controls are intended for implementation verification. The optional local learned verifier requires an admitted candidate. Keep `claim_verification` off by default. To roll back the experiment, omit the flag and retain the existing human-review path.
