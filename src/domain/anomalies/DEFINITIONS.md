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

- **Independent** means a different known upstream. Providers with one upstream count once. A provider whose upstream is unknown never adds independence. Lineage is taken from the calibration window. A later claim can only reduce independence: a provider or node that names another one's upstream counts as part of it, and so do two that name the same new one. A later claim to be independent is not believed, and neither is a node that was not there during calibration. Then a real stall can be withheld until somebody calibrates again.
- **Unusual** is measured against the spread in the calibration window, which ends before the first decision. Changes under 1,500 parts per million never count.
- **Low activity** is affirmed by the provider with the status `no_activity`. Silence is not low activity.
- **Precedence** when several things happen at once: chain, shared upstream, provider, model, conflict, real change. The others are listed as further findings.
- **Corrections** do not rewrite the verdict that was given. They add a restatement, which recomputes the old decision with corrected contents. Delivery faults are not undone by a later backfill.
- **Format changes.** An unknown schema or a coarser rounding is a fault only when independent sources do not confirm the value, or when one rounding step is as large as a disagreement. A provider with an unknown schema never confirms anything.
- **A finality stall** means that the final block stays while the chain goes on, for longer than this chain's own rhythm explains. The rhythm is the usual time and the usual number of blocks between two moves of the final block in the calibration window. One or two missing moves are ordinary. A stall is given when more than two are missing, and never within three minutes of the usual time. A final block that moves too slowly is a stall once it is more than two usual moves further behind than usual. Time without any report of the final block does not count as waiting. A stall that only one lineage reports, while no other one reports finality, is `insufficient_evidence`. With 3 to 7 moves in the calibration window the verdict is `insufficient_evidence`, and with fewer there is none.
- **Reorganizations** explain a subject only when one of its readings used a removed block. The explanation holds for 10 ticks. A single report without linked headers is `insufficient_evidence` for such a subject. Subjects whose readings used other blocks stay `none`.
- **All providers silent.** With the chain seen to advance, the verdict is `unknown`: every provider, a shared cause or our own collection may have failed. Without any chain source it is `insufficient_evidence`.
- **One provider with a new model** is `model_revision`, not a provider fault, for as long as that model has no calibration.
- **A move that reaches providers at different ticks** makes one of them disagree at first. One reading apart is not reported. Two are.
- **One against one** between independent sources is `unknown`.
- **One lineage, nothing unusual** is `none`. The same lineage reporting an unusual change is `insufficient_evidence`.
- **A node source that fails alone** is not a fault of any subject.
- **History.** A threshold needs 30 calibration samples after the first 12 readings. A new level counts as unusual until it is the middle of the last 12 readings, about 6 ticks.

## Added after the adversarial review, before the second set was scored

- **Same time.** Values are compared at a common effective time, within half a tick. A slower source is not blamed for what happened since its last reading. A move that no other current source can confirm is `insufficient_evidence`.
- **No known spread between sources** is `insufficient_evidence` for a subject with two or more, because a wrong one could not be noticed. The same holds when the calibration names no single protocol or unit.
- **A constant offset** in the calibration window is normal for that provider. The classifier cannot tell that a source was always wrong.
- **Chain sources** need calibration. The one exception is the replay of our own headers (`replay_source`). One height counts only when a second independent source is near it.
- **A halt** is measured from the last time the height grew. Feeds that show newer blocks make it `unknown`.
- **Removed blocks** are confirmed one by one. Two reports confirm a block only when both name it. A block that became canonical again stays excluded.
- **History no longer stored** gives a restatement without a new outcome, never a different one.
- **The clock** follows calibrated sources. One record more than 10 ticks ahead waits for a second independent source.

## Added after the second set was scored

- **Repeats while the chain stands still.** A provider that is asked again at an unchanged head can only repeat itself. That is not a duplicate delivery and not a fault.
- **A provider with a new model** measures something else. It has no vote on who else is wrong, as long as two other independent sources can decide.
- **Levels near zero** have no useful ratio to themselves. When any calibration value is under a quarter of the usual size, all changes of that subject are measured against the usual size.

## Added after the third set was scored

- **Repeats** count as a fault only when there are more of them than in the calibration window.
- **Coming back is not a move.** When at least as many independent sources stayed at the level as came to it, there is no `legitimate_change`.
- **Levels near zero** use one fixed base for every distance, so that a large wrong value cannot serve as its own base.

## Added after the fourth set was scored

- **Sources and chains with random waits.** When at least three waits in the calibration window exceed the usual limit, long waits are part of the pattern. The limit is then half as much again as the longest one. One or two long waits are treated as faults and change nothing.
- **Behind the chain** is counted in blocks on a fast chain. On a slow chain the limit is two minutes, measured by its time per block, but never less than one block.
