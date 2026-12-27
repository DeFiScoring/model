# Is a source there at all? The availability monitor

Record for [#229](https://github.com/DeFiScoring/model/issues/229). The code is `native/rust/crates/dsi-anomaly/src/availability.rs`.
It runs beside the classifier, which is unchanged and stays the default. Nothing reads the monitor yet.
All tapes are synthetic. The author of the monitor also wrote them, so they are not a blind test.

## Plan, committed before a held-out tape was scored

Control: `classify` with `Config::default()`. Challenger: `availability` with `Policy::default()`.

The operating point comes from the seven development families with six seeds each
(`cargo run --release --locked -p dsi-anomaly --example availability_study -- grid`).
`least_missed` is 3, like the classifier. `odds` is 10,000: the smallest tried power of ten without a false tick on them.

| Tapes | Digest of records and truth |
|---|---|
| Development, 7 families, seeds 11 to 16 | `60a3b6a97c4d9bb7a9a2da864f322e0a6f7c712e40aec0a73de1a4982f8e629a` |
| Held out, 20 families, seeds 70001 to 70010 | `8a3a3ce7f64851729af12a72e747062ef318e9d237243905ec8252e2613a6fb0` |

Both methods answer the same question: was this feed, on this subject, at this tick, silent, empty or stale?
A finding of the classifier counts when it names the feed with one of nine causes in `tests/tapes/study.rs`. Abstentions that name the feed count too.
An incident is found when the feed is flagged during it. The 12 ticks after an incident count as neither quiet nor part of it.

The challenger fails when one of these does not hold on the held-out tapes:

1. No reorganization is confirmed from reports of one source or one upstream, or from reports of different blocks.
2. It misses fewer incidents than the control in total.
3. It has no more false quiet ticks than the control in total.
4. It finds no fewer incidents than the control in any family.
5. Its median delay is at most 2 ticks longer than that of the control.
6. A replay with restarts and records in another order gives the same digest.

If one fails, the result is reported as it is and the policy is not tuned on these tapes.
If all hold, the monitor may be proposed for adoption. Adoption itself needs a review by a person.
