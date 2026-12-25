// What each calculation rests on. A caller must show this with a number: the
// unit, the direction of rounding, the assumptions and the exact source.
// Rules were read from the source and written again from their arithmetic.
// No contract code is copied. A deployed contract can run other code: use
// deployment.mjs to find out which release a contract ran at a given block.
import { deepFreeze } from "../../replay/lib/canonical.mjs";

const npm = (name, version, sha256) => ({ registry: "https://registry.npmjs.org", name, version, tarball_sha256: sha256, read_on: "2026-12-25" });
const git = (repository, commit, path) => ({ repository, commit, path, read_on: "2026-12-25" });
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
});
