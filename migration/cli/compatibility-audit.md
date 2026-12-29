# Product compatibility audit

The model revision is `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`. Website main was `43438c2c51ea93baa4f95e34c45d653a8e134fe1` at the audit. The model lock pins `d740b7258cf955ba16dcd1bbd9726634cf62a8a4` and reproduced with digest `23154c2be7e77a5651a4de69bfa02976c1af0caaa1797977cc027a9733265c8e`. Product reuse remains unreviewed. The audit reads Git objects and stores path names, object IDs, digests and classifications.

| Immutable product snapshot | Same as lock | Changed | Missing or unreadable | Changed tracked contracts | Changed since preceding tree |
| --- | ---: | ---: | ---: | ---: | ---: |
| `0b92a85eb254cd0d06be390828f68553829ee3aa` | 320 | 117 | 0 | 16 | 117 |
| `bcd89d0d97265c727f33722459a0096d76d21171` | 215 | 222 | 0 | 31 | 115 |
| `92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8` | 206 | 231 | 0 | 33 | 62 |
| `43438c2c51ea93baa4f95e34c45d653a8e134fe1` | 206 | 231 | 0 | 33 | 0 |

The inventory reconciles 437 paths per snapshot. The current tree adds 407 paths and removes six compared with the locked tree. All six removed paths are outside the lock. The matrix lists the 25 new intelligence paths separately. Every file under `tools/intel/contracts/` is already mapped. The current matrix flags 30 contract behavior changes and three incompatible version declarations in backfill checkpoints, collector uploads and failure records. The context import gate refused the current revision with `upstream_drift`.

`compatible` means the pinned blob is available and identical. `incompatible` marks a detected structural break or changed contract identifier. `obsolete` marks a previously pinned file that disappeared. `unreviewed` covers other changes, unreadable objects and newly discovered contracts. These labels describe how the source compares with the pinned inventory. Import clearance still requires its own review.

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

The model probes ran against the existing typed fixtures at the model pin. They recorded 76 passes across registry documents, adaptation, routing, release and workflow tests. The adaptation qualification case returned `wrong_purpose` where the fixture expects `evidence_is_synthetic`. Nine registered workflow cases failed during setup with `evidence_of_other_capability`. Both outcomes reproduced on clean `main`. The six independent receipt tests passed. Keep the affected integration decisions blocked until their owners reconcile the synthetic qualification fixtures and repeat the workflow checks.

## Reproduce

Use a complete, read-only local mirror with all five website commit objects. A blob-filtered clone can lack objects needed by native compatibility commands. The audit disables lazy fetching so an unavailable blob becomes unreadable.

```sh
dsi compat verify --website "$WEBSITE"
dsi compat drift --website "$WEBSITE" --rev 43438c2c51ea93baa4f95e34c45d653a8e134fe1
dsi compat gate tools/intel/contracts/context.v1.json --website "$WEBSITE" --rev 43438c2c51ea93baa4f95e34c45d653a8e134fe1
python3 migration/cli/audit_compatibility.py --website "$WEBSITE" --model f3f0f17357686b03d8c7d05cbed56c7d9168c20d \
  0b92a85eb254cd0d06be390828f68553829ee3aa bcd89d0d97265c727f33722459a0096d76d21171 \
  92427a2d1b4f704e35a8dceae56b8b98ab1fdfe8 43438c2c51ea93baa4f95e34c45d653a8e134fe1
python3 -m unittest discover -s migration -p test_audit_compatibility.py
```

Compare the audit output with [compatibility-audit.v1.json](compatibility-audit.v1.json). The SHA-256 is `b91aa5b4cd13214256d7469cff536c0d784d72c5c8143260dee75759b1e6dec0`. Unchanged paths use Git object metadata without loading blob contents. Changed contracts use exact decimal comparison and reject duplicate keys and non-finite numbers. The synthetic tests cover dirty checkouts, missing objects, required-field changes, removed fields and unknown versions. Revert the audit refresh to restore the prior matrix.
