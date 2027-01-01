# JavaScript cutover assessment

**Decision: hold cutover.** Model base `f3f0f17357686b03d8c7d05cbed56c7d9168c20d` still has legacy runtime paths, incomplete parity evidence, and no verified reviewer endorsements. Keep the existing Node checks and runtime available until the independent and owner gates are satisfied. [#107](https://github.com/DeFiScoring/model/issues/107), [#110](https://github.com/DeFiScoring/model/issues/110).

## What remains

| Gate | Evidence at the model base |
| --- | --- |
| Legacy inventory | The transition guard passed. The strict guard found 712 tracked JavaScript paths and five root Node configuration paths. |
| File parity | The ledger records 699 ported, 175 kept, 11 retirement claims, six open and two stale entries across its full inventory. The open entries cover website-backed chain and lending comparisons. The stale entries are the planning text and connector test. |
| Commands and persisted stores | All 19 command and 13 store entries have mappings. There are zero verified reviews for the 710 ported or retirement entries and the 13 mapped stores. |
| Review and authorization | The reconciled endorsement verifier checked 119 claim and store records and verified zero. Technical repeats, current reviewer standing and owner approval remain separate. [PR #382](https://github.com/DeFiScoring/model/pull/382) |
| Website boundary | The model base still locks website `d740b7258cf955ba16dcd1bbd9726634cf62a8a4`. The rehearsal uses website `43438c2c51ea93baa4f95e34c45d653a8e134fe1` through the candidate refresh. [PR #398](https://github.com/DeFiScoring/model/pull/398) |

## Combined rehearsal

The full open-PR manifest refused #378 with `base_has_work_of_its_own`. Its base branch carries work outside the visible open-PR graph. A reviewer needs to reconcile that base before relying on an all-open result. The following separately pinned slice uses the same model base for each PR. [PR #378](https://github.com/DeFiScoring/model/pull/378).

| PR | Tested head | Local merge outcome |
| --- | --- | --- |
| [#382](https://github.com/DeFiScoring/model/pull/382) | `0af91c16271675014505823e6da5db70addc7f13` | Merged in the disposable rehearsal |
| [#383](https://github.com/DeFiScoring/model/pull/383) | `6be828396423fe64086e3eaeec6b1de7b6dfc9ca` | Merged in the disposable rehearsal |
| [#398](https://github.com/DeFiScoring/model/pull/398) | `5405a5bc891031c66b22a65eedb504a163e1e528` | Merged in the disposable rehearsal |
| [#399](https://github.com/DeFiScoring/model/pull/399) | `f60a75ff12090168cc0d5e9a42f6d92554b4d9b8` | Merged in the disposable rehearsal |

The forward and reverse topological orders produced the same tree `59e916f9ce76bd03f96a45e07d866eee244a2663`. The forward commit is `0837511382c3928a4bdaeac7d456aa3a04a96716`. There were no path overlaps, merge conflicts, duplicate schema identifiers or other static audit problems in the slice. The manifest digest is `333cb57ee8d32c5ecac591fee563219c824bc7e61c5d7e02a7ab5aeed0a2678f`. The result is partial. The official harness stopped before running tests because this host does not grant a new network namespace. The installed specialist and its identity comparison, the full repair scenario, and the complete native-only runtime rehearsal remain unverified here. [#48](https://github.com/DeFiScoring/model/issues/48).

The static evidence digest is `95e73b074038785c862db344784daf7ce4052621e54ce3ce9643abb574ed5d55`. The candidate adds or changes three comparison programs under `migration/cli` and `migration/contracts`. A full rehearsal must pin a reviewed version of those programs. In a separate disposable copy of the slice, the cutover procedure removed 716 distinct paths, passed the strict path guard and smoke-tested `dsi help` and `dsi ownership` with only Git on the tool path. Reverting the simulated removal restored the exact starting Git tree. This run verifies the rollback mechanism.

In a container with only loopback, the shared fixture clients passed 230 Python, 176 Go and 203 TypeScript checks. The four reference peers agreed on all 276 process checks. The native CLI separately reproduced the candidate website lock from local Git objects. The two compatibility-audit unit cases passed. The clean-base migration suite passed 87 cases. These checks cover separate parts of the slice.

## Reproduce

Use the pinned revisions in the table and the [stack runbook](../../migration/stack/README.md). Fetch the cited PR heads as local refs. Run the full manifest command first so its independent blockers remain visible. Then use `manifest --only 382,383,398,399` for the scoped rehearsal. The same candidate tree can be compared through the existing contract fixtures and peer checker.

```sh
python3 migration/check_legacy.py
python3 migration/check_legacy.py --cutover
python3 migration/ledger.py
python3 migration/reviews.py fetch --repo DeFiScoring/model --out /tmp/dsi-review-evidence.json
python3 migration/ledger.py --complete --evidence /tmp/dsi-review-evidence.json
python3 migration/stack manifest --git . --repo DeFiScoring/model --only 382,383,398,399 --out /tmp/dsi-stack.json
```

Keep fetched review evidence outside Git. Run the standalone build, isolated scenarios and rollback on a disposable machine that supports the runbook. Require a second reviewer to repeat the checks against the same heads. Revert the report-verifier change to restore the previous report behavior. Do not use this assessment to authorize removal.
