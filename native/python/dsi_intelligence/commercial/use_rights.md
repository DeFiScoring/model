# Source, export and restored-account rights

[Model #327](https://github.com/DeFiScoring/model/issues/327) checks independently verified evidence for an exact source version, purpose, subject, actor, role, tenant and recipient. Provider access or payment supplies no grant. A repository or dataset approval for research supplies no inference, training, publication or commercial permission.

| Proposed use | Evidence the checker requires |
| --- | --- |
| Display, storage or research | The exact use, source version, scope, validity and required attribution in an independently reviewed grant |
| Local inference, hosted AI or commercial inference | A separate grant for that operation. Supply approved processors, purposes and terms as part of the upstream review. |
| Personal export | A grant for the affected subject and a matching current export review. The subject is the only permitted recipient. |
| Client delivery, publication or API resale | Independent authority for the specific use, client or audience, plus evidence that the full projection preserves required attribution and permitted contents |
| Training | Explicit current training rights and the separate applicable dataset and model decisions |

## Rechecking a report or cached result

The caller supplies the requested scope and current clock, the candidate projection and its observed byte digest, and the set of grants. An independent verifier supplies `Standing` for the exact current projection, grant digests and withdrawal checkpoint at the operation's check time. Obtain that standing anew before serving an export, corrected report or cached result. Keep it outside a restored store. Reading a standing record only from the same backup cannot establish freshness. The verifier must consult independently current evidence even inside the previous validity window.

The projection digest binds the contents, complete field lineage, correction predecessor, recipient and purpose. A conclusion that depends on a withdrawn, expired or unlicensed field cannot be repaired by silently dropping that field. A changed report needs a new review. A cached report with unchanged bytes still requires the current withdrawal journal. The checker returns status and reason codes without identifiers, source data or stable wallet markers.

For example, a prepared client export can be supported at 10:00. If the account exits at 10:01, the fresh standing names the newer withdrawal checkpoint. At delivery time, the restored 10:00 journal is unverified and a current journal with the exit withholds the export. A newly reviewed correction of that report stays withheld while the exit applies. Corrections can supersede an accessible server copy. Downloaded copies require a separately agreed remedy and may remain outside service control.

## Account exit and retention

Assess the wallet association, derived report, logs, export, share, billing customer reference and backup under the current notice and responsible processor. A retained category must have an independently reviewed rule for that processor, a bounded retention period and a continued basis. After exit, any record kept under that basis must stay restricted. A rule change or processor substitution requires a fresh review. The check is advisory and does not erase data or attest to actual recovery.

The read-only website review used revision [`cd2ae32530765360e5ebe5626f2a2e4c8bad7a59`](https://github.com/DeFiScoring/website/tree/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59). The existing synthetic recipient test reopens SQLite backups and checks post-withdrawal reads, conditional cache requests, correction history and cross-book isolation. The existing storage test exercises synthetic account deletion with foreign keys on and off, leaves another owner's records intact and preserves the revocation log for restore. Since the issue's original pin, the privacy notice added pseudonymous review telemetry and a 180-day retention promise. The deletion code includes telemetry linked to the account in its erasure batch, and the synthetic telemetry test exercises expiry and pseudonymous workspace deletion. These checks cover source behavior in disposable fixtures. Deployed delivery, deletion, processor handling and restore evidence remain separate. [Revocation and restoration contract](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/docs/data-contracts/pro-revocation-restore.md) · [Recipient regression](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/test/pro-revocation-restore.mjs) · [Account storage regression](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/test/pro-storage.mjs) · [Telemetry regression](https://github.com/DeFiScoring/website/blob/cd2ae32530765360e5ebe5626f2a2e4c8bad7a59/test/risk-review-telemetry-d1.mjs).

## Independent review handoff

| Owner | Evidence needed |
| --- | --- |
| Authority and data steward | Recheck current standing with the durable authority and carry purpose, audience, cutoff, release generation and withdrawal identity. The synthetic dataset research permit applies to aggregate research evidence. [Session 04 authority PR #403](https://github.com/DeFiScoring/model/pull/403) · [Dataset authority #390](https://github.com/DeFiScoring/model/issues/390) |
| Knowledge release | Resolve every parent at the exact current signed release, use, purpose and audience, then recheck before presenting an answer. Supply complete lineage and independently current withdrawals for downstream checks. [Session 08 signed release PR #410](https://github.com/DeFiScoring/model/pull/410) · [Knowledge release #8](https://github.com/DeFiScoring/model/issues/8) |
| Data steward and counsel | Confirm eligible audiences and jurisdictions, source terms, attribution, processing purposes, processor agreements, client-delivery and redistribution terms, and retention. Unavailable decisions remain open. [Product licence #195](https://github.com/DeFiScoring/website/issues/195) · [Perimeter #544](https://github.com/DeFiScoring/website/issues/544) · [Plan rights #324](https://github.com/DeFiScoring/model/issues/324) |
| Account privacy, report assurance and recovery | Supply approved exit, export and erasure dispositions, correction contact, remedies for downloaded copies, and independent post-backup evidence. [Product revocation #751](https://github.com/DeFiScoring/website/issues/751) · [Tenant isolation #822](https://github.com/DeFiScoring/website/issues/822) · [Product notices #541](https://github.com/DeFiScoring/website/issues/541) · [Dated review #326](https://github.com/DeFiScoring/model/issues/326) · [Commercial parent #322](https://github.com/DeFiScoring/model/issues/322) |

From `native/python` run `uv run --offline --frozen pytest -q tests/commercial/test_use_rights.py` on Python 3.12 and 3.13. The 1,000-grant replay uses a frozen clock and checks identical decisions repeatedly before and after the withdrawal sequence. No live product calls are required.
