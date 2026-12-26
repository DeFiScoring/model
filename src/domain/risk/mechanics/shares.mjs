// Shares of a pool of assets: vaults and staking receipts.
import { FixedError, mulDiv } from "../../lending/fixed.mjs";

const need = (ok, code) => { if (!ok) throw new FixedError(code); };
const amount = (x) => { need(typeof x === "bigint" && x >= 0n, "amount_required"); return x; };

/** Vault with virtual shares and one virtual asset. `offset` is the number of extra share decimals. See METHODS["vault-shares"]. */
export function vault({ assets, supply, offset = 0 }) {
  amount(assets); amount(supply); need(Number.isInteger(offset) && offset >= 0 && offset <= 18, "bad_offset");
  const S = supply + 10n ** BigInt(offset), A = assets + 1n, shares = (x, mode) => mulDiv(amount(x), S, A, mode), worth = (x, mode) => mulDiv(amount(x), A, S, mode), to = (da, ds) => ({ assets: assets + da, supply: supply + ds, offset });
  return {
    deposit: (x) => { const s = shares(x, "floor"); return { assets: x, shares: s, next: to(x, s) }; },
    mint: (s) => { const x = worth(s, "ceil"); return { assets: x, shares: s, next: to(x, s) }; },
    withdraw: (x) => { const s = shares(x, "ceil"); need(x <= assets && s <= supply, "more_than_vault_holds"); return { assets: x, shares: s, next: to(-x, -s) }; },
    redeem: (s) => { const x = worth(s, "floor"); need(x <= assets && s <= supply, "more_than_vault_holds"); return { assets: x, shares: s, next: to(-x, -s) }; },
    /** A gain, a donation or a loss changes the assets behind every share. */
    revalue: (change) => { need(typeof change === "bigint" && assets + change >= 0n, "loss_above_assets"); return to(change, 0n); },
    worth: (s) => worth(s, "floor"),
  };
}

/** Staking receipt. The wrapped token holds shares, the plain one shows a balance that moves with the rate. See METHODS["staking-shares"]. */
export function staking({ ether, shares }) {
  need(typeof ether === "bigint" && typeof shares === "bigint" && ether > 0n && shares > 0n, "empty_pool");
  const sharesFor = (x) => mulDiv(amount(x), shares, ether, "floor"), etherFor = (s) => mulDiv(amount(s), ether, shares, "floor");
  return {
    sharesFor, etherFor, etherForUp: (s) => mulDiv(amount(s), ether, shares, "ceil"),
    wrap: (balance) => { need(balance > 0n, "zero_amount"); return sharesFor(balance); }, unwrap: (wrapped) => { need(wrapped > 0n, "zero_amount"); return etherFor(wrapped); },
    /** An accepted report of rewards (positive) or slashing (negative). Shares do not change. */
    report: (change) => { need(typeof change === "bigint" && ether + change > 0n, "loss_above_pool"); return { ether: ether + change, shares }; },
  };
}
