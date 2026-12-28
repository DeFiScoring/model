# Alert timelines and explanations (#26)

Everything here is inert and synthetic. No code can reach a person, a queue, a network address or a customer-facing route, and no model is called.

| File | Purpose |
|---|---|
| `timeline.mjs` | Independent replay of crossings, hysteresis, dwell, coverage loss and recovery; the timeline as known at a past time; ledger and incidents |
| `delivery.mjs` | Notices sent to in-memory sinks only. A lost acknowledgement stays `unresolved`. |
| `detection.mjs` | Shared repricing against a fixed schedule: lead time, misses, false alerts and duplicates |
| `agent-drift.mjs` | Compares a model system with the one that was evaluated: changed parts, failures, citations, refusals, unsupported answers, task mix, latency and memory |
| `incident-record.mjs` | Builds the fact record of one incident from its readings, as known at one time |
| `explain.mjs` | Checks a generated explanation against a deterministic fact record |

**Corrections.** A revised reading never rewrites history. The ledger keeps the first entry and adds `retracted` or `amended` with the time the revision arrived. An incident keeps its id while its breach, or an overlapping span, still exists. If a revision moves the breach past the old clear, the incident is retracted and a new one is opened. Each ledger entry has its own notice, so an alert that is raised again after a correction is sent again. An undelivered notice is not retried once a newer one about the same event was sent; it stays `unresolved`.

**Explanations.** A draft is a list of typed claims with text. For each claim the checker recomputes the fact and builds the few sentences that may state it. The text must be one of them exactly. A writer chooses facts, order and phrasing, and nothing else. A rounded number is shown as "about". Only two readings of one series can rise or fall. A refused draft becomes the deterministic template. A withdrawn, stale, altered or other-tenant record shows no number at all.

The record is checked too. Each value must be stated by the evidence it cites, in the same unit and for the same time. A glossary that the caller supplies fixes the label and unit of each field and the name of each subject, so a record can neither swap two labels nor carry a sentence of its own. The evidence is part of the record. Whoever writes both can still state a wrong number consistently, so records must come from `incidentRecord()` or another trusted source.

**From readings to text.** `incidentRecord()` cites the readings behind an incident. A test replays one frozen story with a crossing, a short recovery, a gap and two late corrections: the first correction changes the number in the text, and the second retracts the incident, after which no explanation is given.

**Drift of a model system.** A changed or unknown model, corpus, policy, runtime, methodology or evaluation gives `requalify`, however good the results look. A worse rate or cost gives `investigate`. It needs both a small p-value and a change that matters. Missing observations and small samples are reported, never read as good. Tested with one seeded fault per kind and 400 quiet comparisons; no real model was watched.

**Checked against the product.** With `DSI_WEBSITE_CHECKOUT` set to a checkout of commit `a76ae67c`, a test compares `timeline()` with the pinned `worker/lib/alert-state.js` on 4,000 random timelines. Events, times, state and coverage agree. The product code reads binary numbers, so the test uses values that both sides represent exactly.

**Limits.** The sentences are English and few, so most free drafts will be refused and replaced by the template. The glossary is trusted. An observed tick without a value is a gap here, while the product treats it as an observed absence. Whether local summaries are ever worth it is not measured here. The delta (score change) alert kind is not covered. Incident history is rebuilt at every arrival, so its time grows with the square of the readings: 0.3 s for 200, 1.3 s for 400. The detection comparison is a method, tested on invented paths; it says nothing yet about the product's real lead time.
