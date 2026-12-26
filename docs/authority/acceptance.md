# Security evidence for #3, #14, #18, #31 and #47

**None of these issues is ready to close.** This page says what was shown, by whom, and what only a person can add.

| Kind of evidence | What it means here |
|---|---|
| Test identity | A key that a test made in memory. It proves that the code checks signatures. It proves nothing about a person |
| Automated check | The tests in this repository, also in CI. The author of the code wrote most of them |
| Independent agent review | An agent without part in the code attacked it four times. It is a model, not a person |
| Human approval | **None yet** |

The reviews looked at `37a0ba2`, `9f33213`, `441c345` and `046a76a`. They found 13, 12, 6 and 9 defects. The fourth looked at the fixes of the third on `main`, so finished code still had some. The same agent then checked the fixes of the fourth, and found two of the nine only partly fixed. Then another agent attacked `8398105` and found no serious defect, but five smaller ones and eleven guards without a test. These are fixed too, except for the limits here. Nobody has checked the changes after that. Two limits remain. If one person signs two contradicting settlements, both arrive in the same millisecond and the second one fails without a refusal, both are recorded as done, because the task store does not say which decision it used. And if somebody rebuilds or drops the `meta` table, a stop cannot become durable. New work stays refused as long as the stop file is there, but `halt` reports an error. All but the documented limits are fixed, and each fix has a test. The pull request names the revision that was tested and its results.

## #3 Capability policy

| Requirement | Evidence | State |
|---|---|---|
| Refused by default | `vectors.v1.json`, `test/capabilities/broker.test.mjs`, hostile requests in `test/authority/hostile.test.mjs` | Automated |
| No production capability exists | `policy.v1.json`; every tool in the tests is synthetic | Automated |
| A stop holds at once, also under load | `stop.test.mjs`, `queue.test.mjs`, the drill `stop-under-load` | Automated, reviewed by an agent |
| Withdrawals survive damage and restores | `tamper.test.mjs`, `test/ops` | Automated, reviewed by an agent |
| Limits and roles fit the real work | – | **Owner decides** |
| The host checks who opens a session (D13), and agents run as another user (D12) | Nothing in this repository | **Open** |

## #14 Isolation

| Requirement | Evidence | State |
|---|---|---|
| Every mandatory probe passes on one named backend | 89 probes. `dsi-ops.mjs isolation --revision SHA` prints each with kernel, image and filter digest, and refuses another checkout | Automated on a disposable VM and in CI |
| The probes can fail | `probes.test.mjs` weakens the jail in more than 20 ways, and each is noticed | Automated |
| Holds beside other work | 8 qualifications at once, and qualifications beside real jobs | Automated |
| The backend for real use is named | – | **Owner decides** |
| Somebody else reads `jail.c` and `seccomp.mjs` | Attacked by an agent | **Person needed** |

## #18 Independent review

| Requirement | Evidence | State |
|---|---|---|
| A verdict belongs to exact bytes and base | `verdict.test.mjs`, `submit.test.mjs` | Automated |
| Nobody reviews the own work, under any name or key | `evidence.test.mjs` | Automated, reviewed by an agent |
| Cheating patches fail | `verify-in-jail.test.mjs` | Automated |
| A second reviewer with an own key reaches the same verdict | Simulated with test keys only | **Person needed** |

## #31 Recovery

| Requirement | Evidence | State |
|---|---|---|
| Restore brings back no withdrawn knowledge, used approval or old lease | 19 drills, two full runs | Automated |
| Interrupted, full disk, damaged, outdated or withdrawn meanwhile | The same drills | Automated |
| Times | `ops/runbooks/README.md`: small synthetic data on one VM | Measured. **The owner accepts targets** |
| An operator follows the guide without help | – | **Person needed** |

## #47 Approvals

| Requirement | Evidence | State |
|---|---|---|
| One signature, one effect, also with many processes and crashes | `test/authority`, own attacks of the agent with 9 processes and random kills | Automated, reviewed by an agent |
| A signature for one purpose fits no other | `paths.test.mjs` tries each operation against all others | Automated |
| Every decision path is known | `src/authority/decisions.v1.json`, checked against the source | Automated. The search uses patterns, so it can miss a new style |
| 100 duplicates at once: one effect, p95 measured | `node test/authority/fixtures/contention.mjs`, three runs: one effect each. p95 4.3, 5.0 and 3.8 s, against 1.8, 1.9 and 1.9 s for 100 plain audit entries at once | Measured on one small VM. **The owner accepts targets** |
| No path takes unsigned decisions | [Trust map](trust-map.md): knowledge, memory and the lifecycle need changes by their owners | **Open** |
| Trust policy with real people, keys and issuers | The code refuses anything but test identities | **Owner decides** |
| Security review by a person | – | **Person needed** |

Under heavy load a delivery can wait 10 s for the lock. It is then refused with `authority_busy`, without an effect, and the caller delivers it again. In three rounds with 44 busy processes on 4 cores this happened to 22, 14 and 49 of 100, always with one effect in total.

To take a change of the ledger back, halt first, then `git revert`. The tables keep their format. An operation that a service never confirmed is marked `authentication_missing`; settle those with `reconcile` before the older code runs, because it can overwrite the mark.

## What a person does next

1. Name the backend for #14 and the owner of the trust policy for #47.
2. Let an operator run `ops/runbooks/README.md` and a reviewer read `jail.c`, neither of whom took part in the work.
