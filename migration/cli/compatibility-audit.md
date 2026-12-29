# Product compatibility audit

The model revision is `1d7a4b12f8fe32fd9fbdee9d06f9f974eedc862d`. The current product revision observed on main is `92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8`. The model lock still pins `d740b7258cf955ba16dcd1bbd9726634cf62a8a4`. Its native reproduction digest was `23154c2be7e77a5651a4de69bfa02976c1af0caaa1797977cc027a9733265c8e`. Product reuse remains unreviewed. The audit reads Git objects and stores path names, object IDs, digests and classifications.

| Immutable product snapshot | Same as lock | Changed | Missing or unreadable | Changed tracked contracts | Changed since preceding tree |
| --- | ---: | ---: | ---: | ---: | ---: |
| `0b92a85eb254cd0d06be390828f68553829ee3aa` | 320 | 117 | 0 | 16 | 117 |
| `bcd89d0d97265c727f33722459a0096d76d21171` | 215 | 222 | 0 | 31 | 115 |
| `92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8` | 206 | 231 | 0 | 33 | 62 |

The inventory reconciles 437 paths per snapshot. No new contract paths appeared outside the tracked `tools/intel/contracts/` inventory at these revisions. Outside the lock, the current tree has 403 additions and six removals compared with the locked tree. The matrix lists the 25 newly discovered intelligence paths separately. The current matrix flags 30 contract behavior changes and three unknown versions. Missing artifacts and removed or incompatible fields are distinct outcomes. For custom product descriptions, structural drift stays blocked until a consumer verifies the change. The context import gate refused the current revision with `upstream_drift`.

## Consumer decisions

| Contract area | Observed change | Model owner and decision |
| --- | --- | --- |
| Context and redaction | The context optional record fields and generation rules changed. Credential detection and exclusion lists expanded. Earlier contexts cannot establish the latest exclusions. | #119 and #227. Keep existing exclusion gates. Test that a new exclusion or missing rights produces refusal. |
| Registry, validation and routing | Registry selection and decision fields changed. Model validation removed its provisional marker and changed report and release-signature descriptions. Routing added local-run metadata and changed adapter requirements. | #210, #220 and #119. Treat a removed validation declaration or unknown report form as incompatible with the frozen reader. Recheck a dated synthetic report and a wrong-version report before using the latest form. |
| Experiments and promotion | Experiment rules added a frozen baseline policy, training-rights and licence rules, and more stop/refusal conditions. Promotion dependencies changed. | #221 and #33. Rehearse a frozen control and a mismatched control. Require independent evaluation and human approval under existing authority. |
| Evidence and approval | Admission gates and reasons changed. Reviewer registry rules changed and the signed keyring describes different entry fields. | #286 and #114. A prior approval cannot establish reviewer standing or admission in the newer form. Verify stale, dismissed and wrong-scope evidence through the migration review ledger. |
| Release, sync and revocation | The release predecessor description changed. Sync adds clock state and revocation adds a client rule. | #212, #218 and #219. Recheck predecessor, audience, freshness and revocation before exposing evidence. Require refusal on an expired or substituted source. |
| Queue and replay | Dead-letter redaction changed. Backfill, collector upload and failure-record declarations changed versions. | #14, #15 and #122. Reject unknown versions and use synthetic queue and malformed-record fixtures. |
| Financial and operational risk | The financial reference and fixture list changed and invariants were revised. Stress benchmark interfaces changed. | #112, #214 and #215. Recheck exact units, rounding and refusal behavior against independent synthetic vectors. Product scoring and release authority stay with the product. |

The full digest matrix carries the original map's consumer issue references for each artifact. Empty consumer sets still require owner triage. The review decision stays blocked for all drifted paths. A lock or shared schema update belongs in a separate #2 review.

## Reproduce

Use a complete, read-only local mirror with the four commit objects. A blob-filtered clone can lack objects needed by native compatibility commands. The audit disables lazy fetching so an unavailable blob becomes unreadable.

```sh
dsi compat verify --website "$WEBSITE"
dsi compat drift --website "$WEBSITE" --rev 92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8
dsi compat gate tools/intel/contracts/context.v1.json --website "$WEBSITE" --rev 92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8
python3 migration/cli/audit_compatibility.py --website "$WEBSITE" --model 1d7a4b12f8fe32fd9fbdee9d06f9f974eedc862d \
  0b92a85eb254cd0d06be390828f68553829ee3aa bcd89d0d97265c727f33722459a0096d76d21171 92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8
python3 -m unittest discover -s migration/cli -p 'test_audit_*.py'
```

Compare the audit output with [compatibility-audit.v1.json](compatibility-audit.v1.json). Unchanged paths use Git object metadata without loading blob contents. Changed contract comparisons batch-read the baseline and current blobs. Three shared-host runs took 2.57 s median at the unchanged pin and 3.92 s median on current main. These are command wall times and include Git and serialization overhead. The synthetic test uses both tree versions, modifies the worktree, deletes a blob object, removes a required field, and exercises unknown schema versions. To roll back, remove this audit report and runner. The compatibility lock and import gate retain their existing semantics.
