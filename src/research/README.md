# Research gaps (#30)

Turns open questions, source changes and dossier problems into a private, ordered queue. It fetches nothing, starts no work and changes no knowledge.

```bash
npm run dsi -- research plan BEFORE.json AFTER.json --at 2026-02-01T00:00:00Z --withdrawn IDS.json
```

The command compares two offline snapshots and prints counts. The gaps go to `DSI_HOME/research/queue`. It does not read dossiers or the release store. Code that has them calls `findGaps()` and `openQueue()` directly.

## A gap

Each gap has an accountable role, evidence as IDs and digests, a suggested test, a criterion that closes it, a statement that keeps it open, the affected claims and an expiry date. Role, test and criterion come from one table in `gaps.mjs`.

| Trigger | Gap |
|---|---|
| R01 to R18 without an answer | `open_question` |
| New version, new source or missing source | `source_changed`, `source_added`, `source_missing` |
| New name or protocol ID | `identity_changed` |
| Sources disagree | `source_conflict`, flagged `copies_of_one_origin` if they share one origin |
| Rights lost, or another origin or publication date | `rights_changed`, `provenance_changed` |
| Two current claims, or a past review date | `dossier_conflict`, `review_expired` |
| Evidence revoked, or a licence ended | `evidence_withdrawn`, `rights_expired` |

## Rules

- The same input adds nothing the second time. New evidence updates the gap or opens it again.
- Mirrors of one origin are one change.
- A new version never replaces old evidence. In a conflict, no value is preferred.
- Withdrawn material disappears from the list at once. The queue remembers it, so a later run without the list does not bring it back. A record returns only when the active release serves it again.
- A claim that lost one of its sources keeps its gap while another source is left.
- A closed gap opens again when the record that answered it is withdrawn, or when a new claim is affected.
- Text from a source is never copied into a gap. A source that contains instructions is flagged.
- Closing a gap needs a released record and a human reviewer.

`priority` counts risk and affected claims double and adds uncertainty, age and ease of checking. The weights are a judgment. The number only orders the queue.

## Limitations

- Titles are known for 11 of the 18 questions, because only those are public in this repository. The other seven are `null`.
- A person writes the snapshots and names the upstream group of each source.
- Facts are compared exactly. Two spellings of one date are reported as a conflict.
- Everything has been tested with synthetic sources only.

## Who decided

A decision names a person but proves nothing. Pass `authenticate(envelope, { purpose, subject, at })` to `openQueue()`. It checks the proof and returns the decision, or throws. The purpose is `gap_close`. Without it, a closure is stored and listed with `authenticated: false`.

The port does not make a decision single-use and does not notice a reviewer who is withdrawn later. The authority ledger ([#47](https://github.com/DeFiScoring/model/issues/47)) does the first. Withdraw what the reviewer admitted for the second.
