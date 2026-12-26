// What each calculation rests on. A caller must show this with a number: the
// unit, the direction of rounding, the assumptions and the exact source.
// Rules were read from the source and written again from their arithmetic.
// No contract code is copied. A deployed contract can run other code: use
// deployment.mjs to find out which release a contract ran at a given block.
import { refusal } from "../../replay/lib/refuse.mjs";
import { deepFreeze } from "../../replay/lib/canonical.mjs";

const npm = (name, version, sha256) => ({ registry: "https://registry.npmjs.org", name, version, tarball_sha256: sha256, read_on: "2026-12-25" });
const git = (repository, commit, path) => ({ repository, commit, path, read_on: "2026-12-25" });
const git26 = (repository, commit, path, sha256) => ({ repository, commit, path, sha256, read_on: "2026-12-26" });
const own = { definition: "this repository" };
export const METHODS = deepFreeze({
  "amm-constant-product": { file: "amm.mjs", units: "raw token units", rounding: "output down, required input down and then plus one, minted and burned shares down", assumptions: ["fee 0.3%, kept in the pool", "no protocol fee", "tokens without transfer fee or rebase"], version: "uniswap-v2", source: [npm("@uniswap/v2-core", "1.0.1", "f01288aaf73a89d2ff541b7276cec215ce2c480cafbed33b0da9c89853f976a2"), npm("@uniswap/v2-periphery", "1.1.0-beta.0", "c3f1cda4ee1e00e877eb15ab508e574dfd6ae5e742be97fef41105d84a198784")] },
  "vault-shares": { file: "shares.mjs", units: "raw asset units and raw share units", rounding: "always against the caller: deposit and redeem down, mint and withdraw up", assumptions: ["no fee", "total assets are what the vault reports"], version: "openzeppelin-5.4.0", source: [npm("@openzeppelin/contracts", "5.4.0", "4e4d51f18935b32f0c877bf666ac37f5e5a98e75f03e7a77eb7569f84701f680")] },
  "staking-shares": { file: "shares.mjs", units: "wei and raw shares", rounding: "down, with a separate rounded-up form", assumptions: ["the share rate comes from the last accepted report", "a loss that is not reported yet is not in the rate"], version: "lido-stETH", source: [git("https://github.com/lidofinance/core", "7f496389d66dd66cdb1c3bff7a13b092aa724729", "contracts/0.4.24/StETH.sol"), git("https://github.com/lidofinance/core", "7f496389d66dd66cdb1c3bff7a13b092aa724729", "contracts/0.6.12/WstETH.sol")] },
  "peg-module": { file: "stablecoin.mjs", units: "raw reserve units in, 18-decimal stablecoin out", rounding: "fee down, so in favour of the user", assumptions: ["reserve decimals of at most 18", "fixed price of one", "debt ceiling not modelled"], version: "dss-psm", source: [git("https://github.com/sky-ecosystem/dss-psm", "7d717d88d6b6dfcb346119369647969df6cadad3", "src/psm.sol")] },
  "stablecoin-backing": { file: "stablecoin.mjs", units: "one unit of account, exact fractions", rounding: "none", assumptions: ["reserves are valued by the caller", "an unverified reserve can be worth anything between nothing and its claim"], version: "1", source: [own] },
  "bridge-ledger": { file: "bridge.mjs", units: "raw token units", rounding: "none", assumptions: ["lock-and-mint", "one asset on one route", "the tape holds every message"], version: "1", source: [own] },
  "oracle-reading": { file: "oracle.mjs", units: "raw price with stated decimals, seconds", rounding: "a derived price rounds down", assumptions: ["a round is known from its own time on", "the maximum age is the caller's choice"], version: "1", source: [own] },
  "upgrade-window": { file: "governance.mjs", units: "seconds", rounding: "none", assumptions: ["an operation is ready when its time has come, as in the timelock", "a role that can skip the delay is named by the caller"], version: "openzeppelin-5.4.0", source: [npm("@openzeppelin/contracts", "5.4.0", "4e4d51f18935b32f0c877bf666ac37f5e5a98e75f03e7a77eb7569f84701f680")] },
  "portfolio-ratios": { file: "portfolio.mjs", units: "raw units with stated decimals, exact fractions of the quote currency", rounding: "none, except borrowing capacity, which rounds down to a raw unit", assumptions: ["prices are given", "factor losses add up and stop at the whole position"], version: "1", source: [own] },
  "amm-protocol-fee": { file: "amm.mjs", units: "raw token units and pool shares", rounding: "shares down", assumptions: ["the factory has switched the fee on", "k of the last deposit or withdrawal is known"], version: "uniswap-v2", source: [git26("https://github.com/Uniswap/v2-core", "6a9e7c97860676e0992f22a49665760444c1cdf5", "contracts/UniswapV2Pair.sol", "43a5421b31415868367b62bfa161ca10bcee03778873faad905f5a3e2cce9cbd")] },
  "amm-reserve-value": { file: "amm.mjs", units: "reserve units times price units", rounding: "down", assumptions: ["prices come from outside the pool", "traders bring the pool to those prices without cost"], version: "1", source: [own] },
  "stable-pool": { file: "stable-pool.mjs", units: "raw token units, 18 decimals inside, amplification times 100, fees of 1e10", rounding: "as the source: each step down, and one unit held back", assumptions: ["fixed rates", "fixed amplification, no ramp", "the stored amplification is A times n^(n-1) of the paper, so the factor in the equation is A times n", "no transfer fee"], version: "curve-base-pool", source: [git26("https://github.com/curvefi/curve-contract", "574f44027d089de0eac765f5a74ea5ae96aba968", "contracts/pool-templates/base/SwapTemplateBase.vy", "477d156e423a7b78a1f5a129a1174c4c58c92dd965ca5da52af7c7c76a520a9c")] },
  "range-position": { file: "range.mjs", units: "raw token units, square root of the price with 96 binary places", rounding: "down, as on leaving", assumptions: ["one position", "uncollected fees are not included"], version: "uniswap-v3", source: [git26("https://github.com/Uniswap/v3-core", "5ea68a77cb541c6b3812df783be71ba8c081e25f", "contracts/libraries/SqrtPriceMath.sol", "ddd62e3a94346248677f30f1ab009ef015e71e4b8696dcca890eeabc9dc6c149")] },
  "vault-fees": { file: "withdrawal.mjs", units: "raw asset units, raw share units, fees in basis points", rounding: "fee up", assumptions: ["fees go to an address outside the vault", "a documentation example, which real vaults change"], version: "openzeppelin-5.4.0", source: [git26("https://github.com/OpenZeppelin/openzeppelin-contracts", "c64a1edb67b6e3f4a15cca8909c9482ad33a02b0", "contracts/mocks/docs/ERC4626Fees.sol", "d0021a7320a656e2d245b686e04a85e704d8cfb1f1e2a2a73138dd76cb9bc65c")] },
  "withdrawal-queue": { file: "withdrawal.mjs", units: "wei and raw shares, share rate of 1e27", rounding: "down", assumptions: ["the operator finalizes with one highest rate", "one request is one batch"], version: "lido-withdrawal-queue", source: [git26("https://github.com/lidofinance/core", "7f496389d66dd66cdb1c3bff7a13b092aa724729", "contracts/0.8.9/WithdrawalQueueBase.sol", "68d8919f89198c3d39272b2259a3144bf87a4aa48c570624b025fd86da47d2bb")] },
  "dependency-exposure": { file: "dependency.mjs", units: "one unit of account, exact fractions", rounding: "none", assumptions: ["links are given and not inferred", "a failure reaches everything that depends on it", "a value at risk is the whole holding"], version: "1", source: [own] },
  "parameter-change": { file: "governance.mjs", units: "raw units of the debt", rounding: "to the unit, by search", assumptions: ["prices and positions do not move", "the test of the protocol is given by the caller"], version: "1", source: [own] },
});

/** Variants that have no calculation here. A caller must refuse them and must not take the nearest one. */
export const UNSUPPORTED = deepFreeze({
  "uniswap-v3-swap": "Swaps across ticks and fee growth are not modelled. Only the holdings of one position are.",
  "uniswap-v4-hooks": "A hook can change every rule of a pool.",
  "curve-crypto-pool": "Another invariant with a moving price scale.",
  "curve-amplification-ramp": "The amplification is taken as fixed.",
  "balancer-weighted": "Source not read.",
  "fee-on-transfer-token": "The pool receives less than was sent.",
  "rebasing-token-in-pool": "The balance changes without a transfer.",
  "vault-performance-fee": "Each vault dilutes its holders in its own way.",
  "collateralized-debt-stablecoin": "Liquidation auctions are not modelled.",
  "algorithmic-stablecoin": "The backing is the coin's own market, so no reserve value exists.",
  "burn-and-mint-bridge": "Nothing is locked, so there is nothing to compare claims with.",
  "liquidity-network-bridge": "Claims are met from separate pools.",
  "rollup-exit-window": "Proof and challenge periods depend on the rollup release.",
  "governance-token-vote": "Turnout and capture have no defensible model here.",
});
/** The method, or an error that names the reason. */
export function method(id) {
  if (Object.hasOwn(METHODS, id)) return METHODS[id];
  throw refusal(RangeError, Object.hasOwn(UNSUPPORTED, id) ? "unsupported_variant" : "unknown_method", id);
}
