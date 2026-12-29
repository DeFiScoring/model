# Source, export and restored-account rights

The advisory checker requires an independently verified grant for the exact source version, purpose, subject, actor, role, tenant and recipient. It binds the export check to the independently supplied withdrawal sequence and digest. A restored database with the right sequence label and an incomplete withdrawal list still fails. Paid access supplies no source grant. Run the check when preparing an export and again before delivery, using the current journal both times.

A derived conclusion depends on all of its declared source fields. For example, a licensed input and a second input whose client-delivery grant has expired cannot support an exported conclusion assembled from both. The result withholds the projection and returns reason codes without identifiers or source values. This avoids changing a conclusion by removing an input. An upstream reviewer remains responsible for complete lineage and independently verified grants and withdrawal evidence.

The retention check expects a current notice and the processor and disposition for wallet links, reports, logs, exports, shares, billing references and backups. It distinguishes erased records from a record retained for a reviewed purpose under restricted access and a bounded period. Server-side withdrawal prevents access under the revoked authority. Downloaded copies require correction or other owner-approved remedies and may remain outside service control. The pinned product documentation distinguishes these surfaces. [Product revocation and restoration contract](https://github.com/DeFiScoring/website/blob/92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8/docs/data-contracts/pro-revocation-restore.md)

| Owner | Evidence needed |
| --- | --- |
| Data steward and counsel | Approve audiences, jurisdictions, source terms, attribution, processing purposes, processor agreements, uses by field, retention and professional-use terms. [Product #544](https://github.com/DeFiScoring/website/issues/544), [model #324](https://github.com/DeFiScoring/model/issues/324) |
| Account and product privacy | Supply current notice, documented exit/export/deletion dispositions, correction contact and a separate procedure for downloaded copies. [Product #195](https://github.com/DeFiScoring/website/issues/195), [#751](https://github.com/DeFiScoring/website/issues/751), [#822](https://github.com/DeFiScoring/website/issues/822) |
| Report assurance and recovery | Supply exact report lineage and independent post-backup withdrawal evidence. Verify current rights before reissuing a report after restoration. [Model #326](https://github.com/DeFiScoring/model/issues/326), [#328](https://github.com/DeFiScoring/model/issues/328), [commercial parent #322](https://github.com/DeFiScoring/model/issues/322) |

From `native/python` run `uv run --frozen pytest -q tests/commercial/test_use_rights.py`. The inputs are original synthetic observations and the checker makes no external calls.
