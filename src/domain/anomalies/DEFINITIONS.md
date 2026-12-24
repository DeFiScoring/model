# What each verdict means

One verdict per subject (network, subject, metric) per tick. A verdict at time T may use only records with `first_known_at <= T`.

| Category | Given when |
|---|---|
| `none` | Nothing needs an explanation |
| `provider_incident` | One provider is absent, late, stale, incomplete, repeated, inconsistent with itself, or alone in disagreeing with at least two independent sources that agree |
| `shared_upstream_failure` | Every provider behind one upstream, and at least two of them, shows the same fault while an independent source does not |
| `chain_incident` | The network itself reorganized, stopped, or stopped finalizing. A reorganization needs hash-linked headers or two independent reports. A halt or a finality stall needs two independent node sources |
| `model_revision` | The value changed because the model that computes it changed, and unchanged sources or a restatement of the same time show that |
| `legitimate_change` | At least two independent sources agree on an unusual change |
| `insufficient_evidence` | Something needed to decide is absent: history, calibration, an independent source, protocol identity, confirmation |
| `unknown` | The evidence is there, but it conflicts or fits more than one cause |

The last two are abstentions.

- **Independent** means a different known upstream. Providers with one upstream count once. A provider whose upstream is unknown never adds independence. Lineage is taken from the calibration window, not from later claims.
- **Unusual** is measured against the spread in the calibration window, which ends before the first decision. Changes under 1,500 parts per million never count.
- **Low activity** is affirmed by the provider with the status `no_activity`. Silence is not low activity.
- **Precedence** when several things happen at once: chain, shared upstream, provider, model, conflict, real change. The others are listed as further findings.
- **Corrections** do not rewrite the verdict that was given. They add a restatement, which recomputes the old decision with corrected contents. Delivery faults are not undone by a later backfill.
