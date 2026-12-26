// Integer rounding profiles for Aave-V3-style account valuation.
//
// The rounding rules are not one constant "Aave V3" behaviour. They changed by
// release, and near the liquidation boundary the change can flip the verdict
// (golden case 006). A snapshot therefore has to name the release it came
// from. Behaviour was read from tagged source and re-expressed here from its
// arithmetic definition; no contract code is copied.
//
//   release   balance x index       debt value   threshold     HF division
//   v3.2-3.4  half-up               floor        truncated     half-up
//   v3.5-3.7  coll floor, debt ceil ceil         untruncated   half-up at bps scale, then floor
//
// Two further differences: from v3.6 enabled collateral with a zero threshold
// is included in total collateral (which changes LTV, not HF), and from v3.4
// the compound-interest expansion is a Taylor series instead of a binomial one.

import { refusal } from "../replay/lib/refuse.mjs";

const REPO = "https://github.com/aave-dao/aave-v3-origin";
const src = (tag, commit) => Object.freeze({ repository: REPO, tag, commit, path: "src/contracts/protocol/libraries/logic/GenericLogic.sol", read_on: "2026-12-24" });
const halfUp = { collateral_index: "half_up", debt_index: "half_up", debt_value: "floor", hf: "truncated_threshold", borrow_power: "half_up", mint: "half_up", burn: "half_up" };
const directed = { collateral_index: "floor", debt_index: "ceil", debt_value: "ceil", hf: "untruncated_threshold", borrow_power: "floor", mint: "directed", burn: "directed" };
const mk = (id, rules, zeroLt, interest, source) => Object.freeze({ id, ...rules, zero_threshold_collateral_counts: zeroLt, compound_interest: interest, source });

export const PROFILES = Object.freeze({
  "aave-v3.3": mk("aave-v3.3", halfUp, false, "binomial3", src("v3.3.0", "5431379f8beb4d7128c84a81ced3917d856efa84")),
  "aave-v3.4": mk("aave-v3.4", halfUp, false, "taylor3", src("v3.4.0", "d7a64127dbecb944a73670fbe6fba136329d9e15")),
  "aave-v3.5": mk("aave-v3.5", directed, false, "taylor3", src("v3.5.0", "6138e1fda45884b6547d094a1ddeef43dcab4977")),
  "aave-v3.6": mk("aave-v3.6", directed, true, "taylor3", src("v3.6.0", "5a230ec82fcb10afc7fe7cffa8978752fb17aa2b")),
  "aave-v3.7": mk("aave-v3.7", directed, true, "taylor3", src("v3.7.0", "cff15de6d1271b0c800fc001f4aea4c263e8a597")),
});
export function profile(id) {
  const p = Object.hasOwn(PROFILES, id) ? PROFILES[id] : null;
  if (!p) throw refusal(RangeError, "unsupported_rounding_profile", id);
  return p;
}
