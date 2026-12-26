// Leaving a pool of assets: fees of a vault, cash that is not there, and a
// queue whose payment can be lower than what was asked.
import { FixedError, mulDiv } from "../../lending/fixed.mjs";
import { vault } from "./shares.mjs";

const BPS = 10_000n, RATE = 10n ** 27n, need = (ok, code) => { if (!ok) throw new FixedError(code); }, amount = (x) => { need(typeof x === "bigint" && x >= 0n, "amount_required"); return x; };
const onRaw = (x, bps) => mulDiv(x, bps, BPS, "ceil"), onTotal = (x, bps) => mulDiv(x, bps, bps + BPS, "ceil");
/**
 * A vault with fees on entry and exit, paid to somebody else. See METHODS["vault-fees"].
 * `cash` is what the vault can pay today. The rest is lent out or locked.
 */
export function feeVault({ assets, supply, offset = 0, entry_bps, exit_bps, cash = assets }) {
  need([entry_bps, exit_bps].every((f) => typeof f === "bigint" && f >= 0n && f <= BPS), "bad_fee"); need(amount(cash) <= assets, "cash_above_assets"); const v = vault({ assets, supply, offset }), leave = (total) => need(total <= cash, "not_enough_cash");
  return {
    deposit: (x) => { const fee = onTotal(amount(x), entry_bps), r = v.deposit(x - fee); return { paid: x, fee, shares: r.shares, next: r.next }; },
    mint: (s) => { const r = v.mint(s), fee = onRaw(r.assets, entry_bps); return { paid: r.assets + fee, fee, shares: s, next: r.next }; },
    withdraw: (x) => { const fee = onRaw(amount(x), exit_bps); leave(x + fee); const r = v.withdraw(x + fee); return { received: x, fee, shares: r.shares, next: r.next }; },
    redeem: (s) => { const r = v.redeem(s), fee = onTotal(r.assets, exit_bps); leave(r.assets); return { received: r.assets - fee, fee, shares: s, next: r.next }; },
  };
}
/** Several holders ask at once and the cash is short: what each gets by order of asking, and what each would get by share. Exact order matters only when the state is "short". */
export function shortCash(requests, cash) {
  amount(cash); need(new Set(requests.map((r) => r.id)).size === requests.length, "request_listed_twice"); const asked = requests.reduce((n, r) => n + amount(r.amount), 0n); let left = cash;
  return { state: asked <= cash ? "covered" : "short", asked, unpaid: asked > cash ? asked - cash : 0n, by_order: requests.map((r) => { const paid = r.amount < left ? r.amount : left; left -= paid; return { id: r.id, paid }; }), by_share: requests.map((r) => ({ id: r.id, paid: asked <= cash ? r.amount : mulDiv(cash, r.amount, asked, "floor") })) };
}
/**
 * A withdrawal queue of a staking receipt. See METHODS["withdrawal-queue"].
 * requests: [{ id, amount, shares, at }] in the order of the queue. Payment is the lower of the amount asked and
 * the shares at `max_rate` (1e27), so a loss that is reported while waiting is carried and a gain is not received.
 * The queue stops at the first request that the budget or the time limit does not allow. Nobody is passed over.
 */
export function finalize(requests, { max_rate, budget, not_after }) {
  need(typeof max_rate === "bigint" && max_rate > 0n, "rate_required"); need(Number.isSafeInteger(not_after), "time_required"); let left = amount(budget), locked = 0n, burned = 0n; const done = []; let stopped = null;
  for (const [i, r] of requests.entries()) {
    need(amount(r.amount) > 0n && amount(r.shares) > 0n && Number.isSafeInteger(r.at), "bad_request"); need(i === 0 || (r.id > requests[i - 1].id && r.at >= requests[i - 1].at), "queue_not_in_order"); if (stopped) continue;
    if (r.at > not_after) { stopped = "too_recent"; continue; } const paid = mulDiv(r.amount, RATE, r.shares, "floor") > max_rate ? mulDiv(r.shares, max_rate, RATE, "floor") : r.amount;
    if (paid > left) { stopped = "budget"; continue; } left -= paid; locked += paid; burned += r.shares; done.push({ id: r.id, paid, lost: r.amount - paid });
  }
  return { finalized: done, waiting: requests.slice(done.length).map((r) => r.id), stopped, locked, shares_burned: burned, budget_left: left };
}
