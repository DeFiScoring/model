# Findings

State of 2026-12-26. All inputs are synthetic. A difference on a synthetic input shows what code does with that input. It does not show that a user saw a wrong value. These are findings for the website's owners. Nothing here changes the website.

| Revision | Use |
|---|---|
| `6f483efd7ae75cefc3a2544af292173508a89386` | First check, sections 3 and 4 |
| `63b52140a13e7120e976744206e263e5ac4e7c6d` | Website PR 1582 before its merge |
| `7c638794f5a8fa9101e690931517721b9c13602c` | Website `main` of 25 December. The failed-read defects were found here |
| `fe8ebacdc4711d25e405d65d59e47bca9daf757d` | Website `main` earlier on 26 December. Same results |
| `20c862eb6628e5eee81782a7945ea31152b3c5e4` | Website `main` later on 26 December. Same results |
| `2db143105007a28dc3436fd4d4101f3b92deee35` | Website `main` in the afternoon of 26 December. Fork classifier, position math and observation contract were checked here |
| `d740b7258cf955ba16dcd1bbd9726634cf62a8a4` | Website `main` later on 26 December. **Section 1 describes this one.** The served readers and the alert check were run again. Of the other checked files only the replay module changed |

## 1. What still holds on current `main`

"Served" means that an entry point reaches the code through imports. Both were traced: `worker/index.js` (254 modules) and `worker/analysis-workflow-entry.js` (42 modules).

| Finding | On current `main` | Kind | Served |
|---|---|---|---|
| Compound V3: a failed read counted as zero | **Fixed** by `10593990` for the score and the `/api/defi` page | Defect | Yes |
| Morpho: a failed read hid the debt | **Fixed** in the same commit | Defect | Yes |
| The daily alert check uses incomplete reads | **Fixed** by `5f6bf421c` (below) | Defect | Yes, by the scheduled handler |
| Morpho health factor leaves out interest since the last update | **Open** | Approximation | Yes |
| Zero-threshold collateral in `position-math.js` | **Fixed** by `49921e48`. 2,000 of 2,000 cases equal V3.0. Before, 652 had a wrong average and 189 another verdict | Defect | No |
| Zero-threshold collateral in the replay module | **Fixed at `2db14310`.** 2,000 of 2,000 cases equal V3.0. The module was rewritten since, with rules for each contract version. That version was not checked | Defect | No |
| A source that went back to a block we hold, with nothing above it | **Open.** 233 of 2,000 cases, 94 of them below a finalized block | Missing field: the height of the source | No |
| Late older source revision becomes current | **Open** | Missing field: the revision of the source | The contract is reached, but only the `fixture` adapter is registered |
| Aave rounding by version | **By design.** V3.0 and v3.7 differ in 317 of 2,000 cases placed at the boundary | Version difference | No |
| Coverage input checks | **Fixed**, except that one network with two families and a rank that contradicts the cap are accepted | Defect | No, a research script |

Also fixed on 25 December: replacement at the same or a lower height, replacement of finalized history in those cases, zero and oversized threshold shocks, and debt below the smallest unit. On 26 December `position-math.js` began to round its displayed percentages once instead of twice, and the replay module to refuse a manifest that does not name its pool, provider, code hash and ABI. Neither changes a finding here. In the afternoon two modules began to show a health factor below 1 as at most 0.99 (0.9999 with four places), and the fork classifier to quarantine a replacement when the finalized height is unknown.

### The alert check

`liveLendingHealth` in `worker/handlers/cron.js` reads Aave V3 and Compound V3 for health-factor and liquidation alerts. At `2db14310` it did not look at the mark of an incomplete read. **It now does.**

Smallest case: debt 1,790 and two collaterals of 1,000 at 90%, so the health factor is 1.0056. The last saved value is 1.02. One read fails.

| What fails | At `2db14310` | At `d740b725` | What the inputs support |
|---|---|---|---|
| Nothing | 1.0056 | 1.0056 | 1.0056 |
| Every read | saved value 1.02 | saved value 1.02 | saved value 1.02 |
| **One collateral balance** | no value, read as "no leveraged positions" | saved value 1.02 | saved value 1.02, or unknown |
| The same, and an Aave position at 3 | 3, given as live | 3, marked partial | 3 on one market, unknown on the other |
| The Compound account | no borrower. The empty list was kept for an hour | unknown, nothing kept | unknown, nothing kept |
| One of several chains | the other chains only. The short list was kept for six hours | the other chains, marked partial, nothing kept | partial |

**What remains:** a partial figure can prove "below the limit" and never "safe", which is right. In the fourth row the rule for a limit of 1.1 therefore stays quiet with the reason `partial_health_factor`, although the saved value of 1.02 is below that limit. A person is not told that the check could not be made. Whether to use the saved value there is a choice for the website's owners.

### Zero-threshold collateral in `position-math.js`

**Fixed at `2db14310`.** Smallest case: collateral of 100 at 80%, collateral of 2,000,000 at a zero threshold, debt of 10. Aave V3.0, whose rounding the module states, leaves the second one out: health factor 8. The module gave a protocol value of 0 and now gives 8.

**Impact before the fix:** none on a product route. Tests, qualification scripts and the financial-invariants tool use it.

**What remains:** from v3.6 the contract counts such collateral in the total, so loan-to-value needs the version as well.

### The two missing fields

| Contract | Smallest case | Intended | Recommended field |
|---|---|---|---|
| Fork classifier | We hold 100 to 102. The source now ends at 101, a block we hold | Block 102 is replaced or gone. The answer is "none" | Height of the source's newest block. With it, the reference decides all 2,000 cases |
| Observation envelope | 100, corrected to 101, then the old page with 100 again | 101, or "ambiguous". The answer is 100 | Revision number of the source. With it, the result does not depend on delivery order |

### What the failed-read fix covers

| One read fails | True health factor | On 25 December | On current `main` |
|---|---|---|---|
| Compound: the balance or price of one collateral | 1.8 | 0.9, band "liquidatable" | no number, band "unknown" |
| Compound: all prices, or the asset list | 1.8 | band "no-debt" | band "unknown" |
| Compound: part of the asset list | 1.8 | 0.9, kept for seven days | no number, nothing kept |
| Compound or Aave: the whole account | any | "no positions found" | band "unknown", score marked partial. The text of the pillar still says that no positions were found |
| Morpho: the price | any | no position | a position without a number |
| Morpho: one of two markets | any | the other one, as if complete | the other one, marked incomplete |
| Morpho: the explorer, while a node answers | 1.2 | unknown | 1.2 |

If the Compound contract itself says "liquidatable", the page shows 0.99 also when a read failed. That is a stand-in for the contract's verdict, not a measured health factor.

### Morpho: interest since the last update

The contract adds interest before it decides. The product uses the stored totals. It also leaves out the contract's virtual shares, which matters only in nearly empty markets.

| Time since the last update | Largest overstatement of the health factor |
|---|---|
| up to 12 s | below 1 ppm |
| 1 hour | 29 ppm |
| 1 day | 689 ppm |
| 7 days | 4,805 ppm |

These hold for generated rates up to about 25% a year. For 2,000 accounts placed at the boundary on purpose, 1,510 were safe in the product and liquidatable in the contract, and 5 were the opposite. That rate says nothing about real accounts.

## 2. Evidence

| Evidence | Digest |
|---|---|
| Coverage comparison, all revisions | `c21c23665c0de99ea062dc4eafa5d05b8def4551fd34b668787dce2030e3fc3d` |
| Recheck of the earlier findings, `2db14310` | `c27d82be88c67b4daf4742e263abb637dbf5dda498228ef3daaa85a13480fca3` |
| Served readers, 23 cases and 2,000 accounts, `d740b725` | `34c49bd8e82622d30b2724a2659a91d6b1d04b264aa9892a93da647e5102653f` |
| The same at `7c638794` | `eac0eadb45eed4fd6176460b29a8c5284bc3c42c6dc818eb88537c3846ae817a` |

## 3. First check: coverage calculator and website PR 1582

**Verified.** On 2,000 generated valid snapshots neither revision disagrees with the reference. The 15,248 shares differ by less than 4 parts in 10^16, which is floating-point rounding. In 94 cases the native group has no defined share: the base still answers, and the PR refuses.

Two assets, 5 covered and 3 not covered, give 5/8 = 0.625. Changing one thing gives:

| Input problem | Base | PR 1582 | Reference |
|---|---|---|---|
| Blank cap | 1.0 | refused | refused |
| Negative cap | 2.5 | refused | refused |
| Not a number, infinite or hexadecimal cap | NaN, 0, 0.238 | refused | refused |
| Repeated asset | 0.769 | refused | refused |
| No native asset, or a total of zero | NaN | refused | withheld |
| Broken row | refused, and repeats the row in the message | refused | refused |
| Same asset in other letter case | 0.769 | 0.769 | refused |
| Asset class in other letter case | 1.0 | 1.0 | refused |
| One network with two families | 0.313 | 0.313 | refused |
| Rank contradicts cap | 0.016 | 0.016 | same share, contradiction listed |
| Unknown home written `Unknown` | 0.625 | 0.625 | refused |
| Retrieval time `yesterday` | 0.625 | 0.625 | refused |

PR 1582 at that revision fixes every problem that #46 names and leaves the last six rows open. Four of them were fixed before the merge. The class spelling matters most: the asset silently leaves the denominator. The script is a research tool that people run. It is not a product route.

**The failing website check is not caused by PR 1582.** The `entry-parity` suite gives 162 of 164, with "export: signed in" as the first failure, in three of three runs on the unchanged base and in three of three on the PR. The recorded fixture is out of date: the account export and deletion now include fields for portfolio runs and scenarios. Among first-parent merges the suite passes at `a34801b2` and fails from `9b20e547`, the merge of website PR 1408. The website has since recorded the fixture again: at `4129ab4ef4583ba5b37ebd33cdaed481adb67c01`, on 25 December, the suite passes 164 of 164.

## 4. First check: differences reported with model PR 52

"Used by the product" means that `worker/index.js` reaches the calculation. It was traced through imports and callers at the pinned revision. For Aave positions the product shows the health factor that the contract itself returns, so none of the arithmetic below produces it. For Compound V3 and Morpho the product calculates its own: see section 1.

| Finding | Result | Class | Used by the product |
|---|---|---|---|
| Aave rounding differs from v3.7 | Reproduced | Version difference | No |
| Zero-threshold collateral lowers health | Reproduced | Defect against the declared version, in an unusual state | No |
| Rounding in position mathematics | Reproduced | Version difference; the stated relation is exact | No |
| Replacement at the same or a lower height | Reproduced | Gap in the detection function | No |
| Replacement of a finalized block at those heights | Reproduced | Same gap | No |
| Late older source revision becomes current | Reproduced | Limit of the contract | Only with the `fixture` adapter |

### Aave versions

The replay module declares Aave V3.0. Its results equal the V3.0 rules in every generated case without a zero-threshold leg. From v3.5 the contract rounds debt up and collateral down and no longer cuts the average threshold. For accounts placed on purpose next to the liquidation boundary, V3.0 and v3.7 give different verdicts in 317 of 2,000 cases. That rate says nothing about real accounts. The module must not be used for a market on v3.5 or later.

One consequence was not reported before: up to v3.4, adding collateral can make an account liquidatable. 1,000,000 at 80% covers a debt of 800,000. Adding 100 at 1% cuts the average to 79.99%, and 799,980 no longer covers it. This is how the contract worked, so a test that expects "more collateral is never worse" is wrong for those versions.

### Zero-threshold collateral

Collateral of 100 at 80%, collateral of 2,000,000 at a zero threshold, debt of 10. V3.0 leaves the second one out: health factor 8. Both website modules average it in, the average is cut to zero, and they give 0. In the position module the exact fraction in the same result is still 8.

The state is unusual. In V3.0 an asset needs a loan-to-value above zero to be enabled, and a threshold can be set to zero only when nobody supplies the asset. From v3.6 the contract counts such collateral in the total, and the health factor is still not affected.

### Chain replacement

We hold blocks 100 to 102. The source now serves another block 102, and that is the incoming block. The fork classifier compares only heights below the incoming one, so it answers "none", also when 102 was finalized. In 544 of 2,000 generated cases a replacement at or above the incoming height was missed, 247 of them finalized. All other cases agree. The next block, 103, does reveal the replacement. If the chain stops there or gets shorter, nothing does. The website's tests only pass the next height. Its ingestion module names this classifier for conflicting blocks, which is where the gap would matter.

### Late source revisions

A source sends 100, corrects it to 101, and its old page with 100 arrives again. The contract treats 100 as a new correction, as its rules say. An envelope has no field for the source's own revision, so a real reversal and an old page look the same. The product's recording function refuses items with an older ingestion time, which covers reordered processing but not a late page with a new time. A source revision field would settle it.

### Agreement with PR 52

The lending reference here and the one in PR 52 at `9d02f29b332bf3184494eca5e8a2b596d6b2d231` were written separately. On 3,000 generated accounts for each of v3.3 to v3.7, collateral, debt, average threshold and health factor are equal in all 15,000 comparisons. The module is now on `main`, and the tests repeat the comparison on 400 accounts for each release.

### Further observations in the position module

It is used by tests and qualification scripts, not by the product.

| Input | Result | Expected |
|---|---|---|
| Basis `observed` with a threshold shock of 0 | Computes with a zero threshold and keeps the label `observed` | Refused, as every other shock is |
| Threshold shock of 20,000 basis points | Computes with 200% | Refused, as a leg above 10,000 is |
| Debt worth less than 0.00000001 | Stops with "Division by zero" | A stated outcome |

## 5. Performance

Node 22.24.0, 2.10 GHz Xeon, median of seven runs in a separate process for each row. Peak memory includes Node itself and the generated input.

| Rows | Calculator | Median | Slowest | Peak memory |
|---|---|---|---|---|
| 10,000 | reference | 102 ms | 151 ms | 122 MB |
| 10,000 | website base | 24 ms | 36 ms | 94 MB |
| 10,000 | PR 1582 | 33 ms | 42 ms | 100 MB |
| 20,000 | reference | 228 ms | 288 ms | 165 MB |
| 20,000 | website base | 53 ms | 76 ms | 148 MB |
| 20,000 | PR 1582 | 66 ms | 86 ms | 163 MB |

Time is close to linear. The native shares of all three agree to twelve decimals. The reference is slower because it is exact and hashes every row.

| Evidence | Digest |
|---|---|
| Reference result, 10,000 rows | `ebf5b2601dde467213f1d7062ea7edd34f9d55c66d95ac871ad54c9348c614ad` |
| Reference result, 20,000 rows | `9d9a7938d5e182a708f6125eca51405e2daf1ccb6df8a5b5d654235b950d7352` |
| Coverage comparison, first check | `93c8118a9188f74bded07bd3f018abdcb617cdce2bfb52b1edf98d2ad3ca1140` |
| Verification of the PR 52 differences | `f9518f44e56986048a78eec464012a4eb5243c7f228cced3ac09bc31ef29ace5` |

The tests catch all 62 deliberate changes to the reference: input 9, time 9, denominator 6, arithmetic 5, ranking 8, policy 2, rounding 6, boundary 9 and history 8.

## 6. Unresolved

- Whether any real account has ever held enabled collateral with a zero threshold.
- How often a chain read fails in production, and so how often the served readers show a wrong value.
- Whether website branches that are not on `main` already correct the alert check.
- Whether the website plans to connect the replay, position, fork or ingestion modules to a product route. The findings matter more if it does.
- The product converts the contract's health factor to a double. A value up to 64 parts in 10^18 below one becomes exactly one. No place where this changes a decision was demonstrated.
- The historical market-cap snapshot. It needs the authorized file.
- Rights to use DefiLlama and CoinGecko figures, and clear terms for the public bulk datasets.
- The research in the private Drive folder, which this work could not read.
- Real finality times and replacement frequencies. The evidence holds design statements only.
