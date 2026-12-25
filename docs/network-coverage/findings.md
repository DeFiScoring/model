# Findings

State of 2026-12-25. Website revision: `6f483efd7ae75cefc3a2544af292173508a89386`. Proposed change: website PR 1582 at `63b52140a13e7120e976744206e263e5ac4e7c6d`. The files used here are the same at website `main` on 25 December. All inputs are synthetic. A difference on a synthetic input shows what code does with that input. It does not show that a user saw a wrong value.

## 1. Coverage calculator and website PR 1582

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

PR 1582 fixes every problem that #46 names. The last six rows are what it leaves open. The class spelling matters most: the asset silently leaves the denominator. The script is a research tool that people run. It is not a product route.

**The failing website check is not caused by PR 1582.** The `entry-parity` suite gives 162 of 164, with "export: signed in" as the first failure, in three of three runs on the unchanged base and in three of three on the PR. The recorded fixture is out of date: the account export and deletion now include fields for portfolio runs and scenarios. Among first-parent merges the suite passes at `a34801b2` and fails from `9b20e547`, the merge of website PR 1408. The website has since recorded the fixture again: at `4129ab4ef4583ba5b37ebd33cdaed481adb67c01`, on 25 December, the suite passes 164 of 164.

## 2. Differences reported with model PR 52

"Used by the product" means that `worker/index.js` reaches the calculation. It was traced through imports and callers at the pinned revision. For Aave positions the product shows the health factor that the contract itself returns, so none of the arithmetic below produces it. For Compound V3 and Morpho the product calculates its own. That code was not examined here.

| Finding | Result | Class | Used by the product |
|---|---|---|---|
| Aave rounding differs from v3.7 | Reproduced | Version difference | No |
| Zero-threshold collateral lowers health | Reproduced | Defect against the declared version, in an unusual state | No |
| Rounding in position mathematics | Reproduced | Version difference; the stated relation is exact | No |
| Replacement at the same or a lower height | Reproduced | Gap in the detection function | No |
| Replacement of a finalized block at those heights | Reproduced | Same gap | No |
| Late older source revision becomes current | Reproduced | Limit of the contract | No caller found |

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

## 3. Further observations in the position module

It is used by tests and qualification scripts, not by the product.

| Input | Result | Expected |
|---|---|---|
| Basis `observed` with a threshold shock of 0 | Computes with a zero threshold and keeps the label `observed` | Refused, as every other shock is |
| Threshold shock of 20,000 basis points | Computes with 200% | Refused, as a leg above 10,000 is |
| Debt worth less than 0.00000001 | Stops with "Division by zero" | A stated outcome |

## 4. Performance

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
| Coverage comparison | `93c8118a9188f74bded07bd3f018abdcb617cdce2bfb52b1edf98d2ad3ca1140` |
| Verification of the PR 52 differences | `f9518f44e56986048a78eec464012a4eb5243c7f228cced3ac09bc31ef29ace5` |

The tests catch all 62 deliberate changes to the reference: input 9, time 9, denominator 6, arithmetic 5, ranking 8, policy 2, rounding 6, boundary 9 and history 8.

## 5. Unresolved

- Whether any real account has ever held enabled collateral with a zero threshold.
- Whether the website plans to connect the replay, position, fork or ingestion modules to a product route. The findings matter more if it does.
- The product converts the contract's health factor to a double. A value up to 64 parts in 10^18 below one becomes exactly one. No place where this changes a decision was demonstrated.
- The historical market-cap snapshot. It needs the authorized file.
- Rights to use DefiLlama and CoinGecko figures, and clear terms for the public bulk datasets.
- The research in the private Drive folder, which this work could not read.
- Real finality times and replacement frequencies. The evidence holds design statements only.
