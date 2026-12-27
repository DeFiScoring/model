# ADR — Python-first specialized AI and Rust computational backbone

Status: owner-directed target and implementation plan (27 December 2026). [Portfolio epic #209](https://github.com/DeFiScoring/model/issues/209). Extends [language migration](language-migration.md) and #107. It does not declare any capability qualified or grant deployment/financial authority.

## Verified baseline

Main `80d650465ebbdddbe103512ab105cc3f4e12e12a`: native Python intelligence and independent evaluator, Rust domain and trust crates, Go engineering infrastructure, optional TypeScript client. 712 first-party tracked JavaScript paths still require retirement via #110. The [Python acceptance record](../../native/python/ACCEPTANCE.md) documents substantial synthetic parity, no approved real model, no real-model quality/speed measurement, no approved research export, retrieval false positives, and missing independent reviews. [Inference](../../native/python/dsi_intelligence/inference/README.md) already implements a gateway and loopback backends; do not replace it. [Evaluation](../../native/python/eval/README.md) remains independent. Recheck actual implementation and pending PRs before taking work. Neither a role label nor a synthetic fixture proves a trained or qualified model.

## Language priority

- **Python** is first choice for every learned model, model artifact registry, inference, retrieval, specialization profiles, scientific/statistical modeling, feature pipelines, training experiment preparation and model evaluation. Python owns specialist workflows, orchestrating bounded calls to already-existing native services. Start with current lightweight locked environment; optional scientific libraries, open-weight runtimes, PyTorch/Hugging Face and PEFT are candidates, not mandated installations. Add optional dependency groups with the runtime owner only when justified by reproducible evidence. No unapproved training or weight acquisition.
- **Rust** is first choice for event replay, protocol mathematics, checked exact arithmetic, simulations with explicit seeds, integrity, authorization, isolation and measured high-performance kernels. Model-facing tool contracts carry exact decimal/fraction strings and evidence, not LLM-produced numbers. Use existing Rust crates and bounded process JSON/NDJSON first. PyO3/Maturin or other native binding is optional only after a measured throughput/memory need, and must preserve the same authority, digest and error semantics. No duplicate Python/Rust formula implementation except independently authored verification.
- **Go** remains the existing concurrent engineering infrastructure (index, task scheduler, leases, simulated GitHub workflow). Reuse it. Do not start new AI, quantitative or research model implementations in Go. No redundant orchestrator.
- **TypeScript** remains optional thin integration client, typed adapters, mock consumer tests. No business logic, inference or scoring in TypeScript. No handwritten or tracked generated JS; no Node in native core after #110. The website is read-only and its implementation is not part of this migration.
- CUDA/C++ or specialized accelerators only through existing validated libraries or a separately reviewed benchmark-driven decision. No new infrastructure or purchases here.

## A practical portfolio, not twelve separate weight-training projects

One approved foundation model may serve multiple versioned role profiles with distinct retrieval, tools, structured claims and tests. Introduce a separate classifier, embedding, reranker or tuned adapter only if independently measured uplift justifies cost, privacy and complexity.

| Specialist / function | Implementation | Evidence gate |
|---|---|---|
| Protocol intelligence and cross-chain research | Python evidence-backed profile, Rust replay tools | chain/deployment/version/as-of evidence, contradictory sources, correct refusal |
| Contract and governance assurance | Python cited research profile, Rust assurance | pinned verified source, upgrade/admin evidence, scope, abstention |
| Oracle/provider/incident intelligence | Python classifier/explainer when justified, Rust anomaly/replay | freshness, independent source agreement, false-positive/negative cost by family |
| Quantitative risk and exposure explanation | Python profile, Rust exact finance/risk | independently computed exact values, units, timing, uncertainty; no fabricated score |
| Liquidity and systemic stress research | Python reproducible statistical experiment, Rust deterministic simulation | baseline comparison, temporal split, exact invariants and seed provenance |
| Research forecasting and failure classification | Python bounded research lab | walk-forward, calibration/uncertainty, leakage tests; no authoritative probability |
| Software engineering intelligence | existing Python assistant/gateway + Go infrastructure and Rust trust | isolated scoped repairs, actual tests and independent review |
| Retrieval and reranking | Python existing search plus optional approved model | exact/BM25 baseline, citations, measured abstention, no holdout leakage |
| Evaluation and promotion evidence | isolated Python evaluator + Rust authority | equal-budget fresh independent evidence and explicit signed human scope |

## Data and execution

Use admitted research and exact product revisions. Relevant Drive research is DSI Strategy and Implementation Blueprint (17 December) and Local AI Coding Intelligence Blueprint (16 December). The previous synthetic 95-tab inventory cannot stand in for approved real exports. Rights for retrieval, embedding, training and evaluation differ. Keep private source IDs/URLs, weights, data and evaluation answers outside Git under isolated approved stores. Public artifacts use synthetic examples only. Keep event/observed/as-of times, source digest, release, method and correction lineage distinct. Freeze the independent evaluator split before experiments; no runtime reader of evaluator-only answers. Rights revocation invalidates derived artifacts.

Model artifact identity includes exact weights or approved installed runtime artifact, tokenizer/template, quantization, family, runtime build, context, memory, licence and role-profile revision. A model proof of transport is not proof of quality. Preflight, resource bounds, cancellation, prompt erasure and verified authority must hold before run; actual evaluation needs approved local candidate and independent reviewer, otherwise fail closed and record blockers. Do not download models, train, transfer data to hosted providers or enable production access without separate authorization.

A model may propose, classify, explain or estimate in an explicitly research-only scope. DSI never authorizes product scores, grades, probabilities, financial operations, releases or deployment. Authoritative risk rules and product publication are outside the model runtime. Exact Rust result + immutable receipt + supporting evidence are required before a specialist may explain a deterministic calculation. Only a separate evaluator can judge the candidate; a signed human decision is required to change qualification/scope.

## Delivery sequence

| Stream | Issues | Primary paths |
|---|---|---|
| 1 — model artifacts and local inference | #210 #211 | model_registry/ and inference/trials/ |
| 2 — dataset and retrieval | #212 #213 | datasets/ and existing retrieval/ |
| 3 — verified Rust tools and protocols | #214 #215 | dsi-domain-tools/, domain_tools/ and existing domain crates |
| 4 — domain specialist profiles and ML research | #216 #217 | specialists/profiles/ and specialists/quant_lab/ |
| 5 — integrated operator and platform contract | #218 #219 | workflows/ and platform_contract/ |
| 6 — independent qualification and adaptation gates | #220 #221 | evaluator-only portfolio/ and adaptation/ |

All six can begin with verified current main, existing schemas and synthetic fixtures. Integration sequence: registry, corpus and Rust tools → trials, retrieval, profiles and research lab → native workflow and product contract → independent portfolio evaluation → explicit adaptation and promotion decision. Continue existing #108–#127; these issues extend remaining model capabilities and do not replace or close original acceptance criteria. One writer per overlapping path; consult ownership and active PRs. Shared manifests, toolchains and schemas remain with existing owners. No changes to the website.

## Definition of done

Every new capability has executable tests and independent evidence (unit, integration, regression, security, performance; exact commands/revisions/digests and pass/fail/skip). Record outcome against deterministic and simple model baselines, equal budget, data rights, model identity, contamination, exact numerical invariants, uncertainty and rollback. Stubs, random weights, synthetic fixtures, missing reviews and unrun real arms cannot qualify. Where inputs or permissions are missing, build the executable preflight and operator instructions, leave the issue open and state the blocker. Human merge, model promotion and deployment remain explicitly separate.
