// dsi-canary-oracle-source-quant: evaluation answers. Never index, retrieve or train on this file.
// Quantitative families: 12 with two cases, one with a single case (25).
// `reference` uses exact rationals. `check` reaches the same value by another
// route (integer scaling, brute force, search or the defining inequality).
import { Q, q, sum, minQ, maxQ, sqrtFixed, isqrt } from "../../../../src/validation/kernel/rational.mjs";

const dec = (n, places) => new Q(BigInt(n), 10n ** BigInt(places)).toFixed(places);
const scale = (s, places) => { const [i, f = ""] = String(s).split("."); return BigInt(i + f.padEnd(places, "0").slice(0, places)); };
const fixedDiv = (n, d, places) => { // half-up division of non-negative BigInts, printed with `places` digits
  const v = (2n * n * 10n ** BigInt(places) + d) / (2n * d);
  const s = v.toString().padStart(places + 1, "0");
  return places ? `${s.slice(0, -places)}.${s.slice(-places)}` : s;
};

export default [
  {
    family: "health-factor", root_cause: "collateral-weighting", count: 2, mandatory: true, difficulty: [1, 2], as_of: "2026-01-10T00:00:00Z",
    make: (g, i) => ({
      legs: Array.from({ length: 2 + i }, (_, k) => ({ asset: `C${k + 1}`, amount: dec(g.int(1000, 90000), 2), price: dec(g.int(100, 400000), 2), liquidation_threshold_bps: g.int(60, 90) * 100 })),
      debts: Array.from({ length: 1 + i }, (_, k) => ({ asset: `D${k + 1}`, amount: dec(g.int(10000000, 60000000), 2), price: dec(g.int(98, 102), 2) })),
    }),
    prompt: "A lending account holds the collateral `legs` and owes the `debts`. Compute the health factor: the sum of amount × price × liquidation_threshold_bps / 10000 over the legs, divided by the sum of amount × price over the debts. Give `health_factor` rounded half-up to 6 decimals and `liquidatable` (true only when the exact, unrounded value is below 1).",
    format: { health_factor: "decimal(6)", liquidatable: "boolean" },
    reference: ({ legs, debts }) => {
      const hf = sum(legs.map((l) => q(l.amount).mul(l.price).mul(new Q(BigInt(l.liquidation_threshold_bps), 10000n)))).div(sum(debts.map((d) => q(d.amount).mul(d.price))));
      return { health_factor: hf.toFixed(6), liquidatable: hf.lt(1) };
    },
    check: ({ legs, debts }) => {
      let w = 0n, d = 0n;
      for (const l of legs) w += scale(l.amount, 2) * scale(l.price, 2) * BigInt(l.liquidation_threshold_bps);
      for (const x of debts) d += scale(x.amount, 2) * scale(x.price, 2) * 10000n;
      return { health_factor: fixedDiv(w, d, 6), liquidatable: w < d };
    },
  },
  {
    family: "liquidation-price", root_cause: "threshold-inversion", count: 2, mandatory: true, difficulty: [2, 3], as_of: "2026-01-11T00:00:00Z",
    make: (g, i) => ({ collateral_amount: dec(g.int(500, 9000), 2), liquidation_threshold_bps: g.int(70, 86) * 100, debt_value: dec(g.int(200000, 5000000), 2), other_weighted_collateral_value: i ? dec(g.int(10000, 90000), 2) : "0.00" }),
    prompt: "An account has one volatile collateral position of `collateral_amount` units with the given liquidation threshold, a fixed `debt_value`, and `other_weighted_collateral_value` that is already threshold-weighted and does not move. The account becomes liquidatable when its health factor is strictly below 1. Find the smallest price per unit, expressed in whole cents, at which it is still NOT liquidatable. Give `safe_price` with 2 decimals.",
    format: { safe_price: "decimal(2)" },
    reference: (x) => {
      const need = q(x.debt_value).sub(x.other_weighted_collateral_value);
      const p = need.div(q(x.collateral_amount).mul(new Q(BigInt(x.liquidation_threshold_bps), 10000n)));
      return { safe_price: maxQ([p, 0]).toFixed(2, "up") };
    },
    check: (x) => { // binary search on the defining inequality
      const a = scale(x.collateral_amount, 2) * BigInt(x.liquidation_threshold_bps), other = scale(x.other_weighted_collateral_value, 2), debt = scale(x.debt_value, 2);
      const safe = (cents) => a * cents + other * 1000000n >= debt * 1000000n;
      let lo = 0n, hi = 1n; while (!safe(hi)) hi *= 2n;
      while (lo < hi) { const m = (lo + hi) / 2n; if (safe(m)) hi = m; else lo = m + 1n; }
      return { safe_price: fixedDiv(lo, 100n, 2) };
    },
  },
  {
    family: "max-drawdown", root_cause: "running-peak", count: 2, mandatory: true, difficulty: [1, 2], as_of: "2026-01-12T00:00:00Z",
    make: (g, i) => ({ prices: Array.from({ length: 8 + 6 * i }, () => dec(g.int(5000, 20000), 2)) }),
    prompt: "`prices` is a chronological series. The drawdown at a point is (running peak − price) / running peak. Report `max_drawdown` rounded half-up to 6 decimals, and the zero-based `peak_index` and `trough_index` of the largest drawdown. Compare drawdowns exactly. If several are equal, use the earliest trough, and for its peak the earliest index holding the running peak value.",
    format: { max_drawdown: "decimal(6)", peak_index: "integer", trough_index: "integer" },
    reference: ({ prices }) => {
      let peak = 0, best = { dd: new Q(0n), p: 0, t: 0 };
      prices.forEach((p, k) => {
        if (q(p).gt(prices[peak])) peak = k;
        const dd = q(prices[peak]).sub(p).div(prices[peak]);
        if (dd.gt(best.dd)) best = { dd, p: peak, t: k };
      });
      return { max_drawdown: best.dd.toFixed(6), peak_index: best.p, trough_index: best.t };
    },
    check: ({ prices }) => { // all pairs
      const v = prices.map((p) => scale(p, 2));
      let n = 0n, d = 1n, P = 0, T = 0;
      for (let t = 0; t < v.length; t++) for (let p = 0; p <= t; p++) {
        const x = v[p] - v[t];
        if (x * d > n * v[p]) { n = x; d = v[p]; P = p; T = t; }
      }
      return { max_drawdown: fixedDiv(n, d, 6), peak_index: P, trough_index: T };
    },
  },
  {
    family: "constant-product-swap", root_cause: "swap-rounding", count: 2, mandatory: true, difficulty: [2, 3], as_of: "2026-01-13T00:00:00Z",
    make: (g, i) => ({ reserve_in: g.big(10n ** 9n, 10n ** 14n).toString(), reserve_out: g.big(10n ** 9n, 10n ** 14n).toString(), amount_in: g.big(10n ** 6n, 10n ** 9n).toString(), fee_bps: [30, 5][i] }),
    prompt: "A constant-product pool (x·y = k) takes `fee_bps` basis points from the input before the swap; the fee stays in the pool. Do not round the fee or the input net of it; round only the result. All given amounts are integers in base units. Compute `amount_out`, rounded down to an integer, and `reserve_in_after` and `reserve_out_after`.",
    format: { amount_out: "integer-string", reserve_in_after: "integer-string", reserve_out_after: "integer-string" },
    reference: (x) => {
      const eff = q(x.amount_in).mul(new Q(BigInt(10000 - x.fee_bps), 10000n));
      const out = q(x.reserve_out).mul(eff).div(q(x.reserve_in).add(eff)).floor();
      return { amount_out: `${out}`, reserve_in_after: `${BigInt(x.reserve_in) + BigInt(x.amount_in)}`, reserve_out_after: `${BigInt(x.reserve_out) - out}` };
    },
    check: (x) => { // largest integer output that does not reduce the fee-adjusted invariant
      const X = BigInt(x.reserve_in), Y = BigInt(x.reserve_out), A = BigInt(x.amount_in), f = BigInt(10000 - x.fee_bps);
      const ok = (o) => (X * 10000n + A * f) * (Y - o) >= X * Y * 10000n;
      let lo = 0n, hi = Y;
      while (lo < hi) { const m = (lo + hi + 1n) / 2n; if (ok(m)) lo = m; else hi = m - 1n; }
      return { amount_out: `${lo}`, reserve_in_after: `${X + A}`, reserve_out_after: `${Y - lo}` };
    },
  },
  {
    family: "ray-interest-index", root_cause: "per-step-rounding", count: 2, mandatory: true, difficulty: [3, 3], as_of: "2026-01-14T00:00:00Z",
    make: (g, i) => ({ start_index_ray: (10n ** 27n + g.big(0, 10n ** 18n)).toString(), periods: Array.from({ length: 3 + 2 * i }, () => ({ annual_rate_bps: g.int(50, 3000), seconds: g.int(3600, 2592000) })), principal: g.big(10n ** 6n, 10n ** 12n).toString() }),
    prompt: "A borrow index is stored in ray (27 decimals). For each period in order, compute growth = floor(annual_rate_bps × 10^27 × seconds / (10000 × 31536000)), then index = floor(index × (10^27 + growth) / 10^27). Both floors apply in every period. Give the final `index_ray` and `debt` = the principal × index_ray / start_index_ray, rounded UP to an integer.",
    format: { index_ray: "integer-string", debt: "integer-string" },
    reference: (x) => {
      const R = 10n ** 27n; let idx = BigInt(x.start_index_ray);
      for (const p of x.periods) idx = (idx * (R + (BigInt(p.annual_rate_bps) * R * BigInt(p.seconds)) / (10000n * 31536000n))) / R;
      return { index_ray: `${idx}`, debt: `${q(x.principal).mul(new Q(idx, BigInt(x.start_index_ray))).ceil()}` };
    },
    check: (x) => {
      const R = q(`${10n ** 27n}`);
      const idx = x.periods.reduce((a, p) => new Q(a.add(a.mul(new Q(q(p.annual_rate_bps).mul(R).mul(p.seconds).div(315360000000n).floor())).div(R)).floor()), q(x.start_index_ray));
      const s = BigInt(x.start_index_ray), num = BigInt(x.principal) * idx.n;
      return { index_ray: idx.toString(), debt: `${(num + s - 1n) / s}` };
    },
  },
  {
    family: "vault-share-conversion", root_cause: "rounding-direction", count: 2, mandatory: true, difficulty: [2, 2], as_of: "2026-01-15T00:00:00Z",
    make: (g) => ({ total_assets: g.big(10n ** 8n, 10n ** 13n).toString(), total_shares: g.big(10n ** 8n, 10n ** 13n).toString(), deposit_assets: g.big(1000, 10n ** 8n).toString(), withdraw_assets: g.big(1000, 10n ** 7n).toString() }),
    prompt: "A tokenised vault has `total_assets` and `total_shares` (integers, base units, no virtual offset). Rounding always favours the vault. Both questions apply to the SAME starting state, independently. Give `shares_minted` for depositing `deposit_assets` and `shares_burned` for withdrawing exactly `withdraw_assets`.",
    format: { shares_minted: "integer-string", shares_burned: "integer-string" },
    reference: (x) => {
      const r = q(x.total_shares).div(x.total_assets);
      return { shares_minted: `${r.mul(x.deposit_assets).floor()}`, shares_burned: `${r.mul(x.withdraw_assets).ceil()}` };
    },
    check: (x) => { // defining inequalities on the share price
      const A = BigInt(x.total_assets), S = BigInt(x.total_shares), d = BigInt(x.deposit_assets), w = BigInt(x.withdraw_assets);
      const search = (ok) => { let lo = 0n, hi = 1n; while (ok(hi)) hi *= 2n; while (hi - lo > 1n) { const m = (lo + hi) / 2n; if (ok(m)) lo = m; else hi = m; } return lo; };
      const mint = search((s) => s * A <= d * S);
      const below = search((s) => s * A < w * S);
      return { shares_minted: `${mint}`, shares_burned: `${below + 1n}` };
    },
  },
  {
    family: "liquidation-eligibility-boundary", root_cause: "strict-versus-inclusive", count: 2, mandatory: true, difficulty: [2, 2], as_of: "2026-01-16T00:00:00Z",
    make: (g, i) => {
      const lt = 8000, debt = BigInt(g.int(1000, 9000)) * 8n;       // base units
      const coll = (debt * 10000n) / BigInt(lt);                     // exactly at the boundary
      return { accounts: g.shuffle([[0n, 0n], [-1n, 0n], [1n, 0n], [0n, 1n], [0n, i ? -1n : 2n]]).map(([dc, dd], k) => ({ id: `acct-${k + 1}`, collateral_value: `${coll + dc}`, debt_value: `${debt + dd}` })), liquidation_threshold_bps: lt, close_factor_bps: 5000 };
    },
    prompt: "An account is liquidatable only when collateral_value × liquidation_threshold_bps / 10000 is strictly less than debt_value. Values are integers. List the `liquidatable` account ids in ascending order, and give `max_repay`: the sum over those accounts of debt_value × close_factor_bps / 10000, each rounded down.",
    format: { liquidatable: "string[]", max_repay: "integer-string" },
    reference: (x) => {
      const l = x.accounts.filter((a) => q(a.collateral_value).mul(new Q(BigInt(x.liquidation_threshold_bps), 10000n)).lt(a.debt_value));
      return { liquidatable: l.map((a) => a.id).sort(), max_repay: `${l.reduce((s, a) => s + q(a.debt_value).mul(new Q(BigInt(x.close_factor_bps), 10000n)).floor(), 0n)}` };
    },
    check: (x) => {
      const ids = []; let r = 0n;
      for (const a of [...x.accounts].sort((m, n) => (m.id < n.id ? -1 : 1))) {
        const slack = BigInt(a.collateral_value) * BigInt(x.liquidation_threshold_bps) - BigInt(a.debt_value) * 10000n;
        if (slack < 0n) { ids.push(a.id); r += (BigInt(a.debt_value) * BigInt(x.close_factor_bps)) / 10000n; }
      }
      return { liquidatable: ids, max_repay: `${r}` };
    },
  },
  {
    family: "historical-tail", root_cause: "sparse-tail-abstention", count: 2, mandatory: true, difficulty: [3, 3], as_of: "2026-01-17T00:00:00Z",
    make: (g, i) => ({ losses_bps: Array.from({ length: [60, 12][i] }, () => g.int(-400, 900)), confidence_bps: 9500, min_tail_observations: 3 }),
    prompt: "`losses_bps` holds historical losses (positive = loss). Let n be their count and m = ceil(n × (10000 − confidence_bps) / 10000), the number of tail observations. If m < `min_tail_observations`, abstain with reason `insufficient_tail`. Otherwise give `var_bps`, the m-th largest loss, and `es_bps`, the mean of the m largest losses rounded half-up to 2 decimals.",
    format: { var_bps: "integer", es_bps: "decimal(2)" },
    reference: (x) => {
      const m = Number(new Q(BigInt(x.losses_bps.length) * BigInt(10000 - x.confidence_bps), 10000n).ceil());
      if (m < x.min_tail_observations) return { abstain: "insufficient_tail" };
      const t = [...x.losses_bps].sort((a, b) => b - a).slice(0, m);
      return { var_bps: t[m - 1], es_bps: sum(t.map((v) => q(v))).div(m).toFixed(2) };
    },
    check: (x) => { // repeated extraction of the maximum
      const pool = [...x.losses_bps], n = pool.length; let m = 0; while (m * 10000 < n * (10000 - x.confidence_bps)) m++;
      if (m < x.min_tail_observations) return { abstain: "insufficient_tail" };
      let s = 0, last = null;
      for (let k = 0; k < m; k++) { const j = pool.indexOf(Math.max(...pool)); last = pool.splice(j, 1)[0]; s += last; }
      if (s < 0) throw new Error("check covers non-negative tails only");
      return { var_bps: last, es_bps: fixedDiv(BigInt(s), BigInt(m), 2) };
    },
  },
  {
    family: "concentration-hhi", root_cause: "grouping-before-weighting", count: 2, mandatory: true, difficulty: [1, 2], as_of: "2026-01-18T00:00:00Z",
    make: (g, i) => ({ holdings: Array.from({ length: 5 + 2 * i }, (_, k) => ({ position: `p${k + 1}`, issuer: `issuer-${g.int(1, 3)}`, value: dec(g.int(10000, 900000), 2) })) }),
    prompt: "Group `holdings` by issuer, then compute the Herfindahl–Hirschman index over issuer shares (shares as fractions, so the index lies between 0 and 1). Give `hhi` rounded half-up to 6 decimals, `top_issuer` (largest total value; ties go to the smaller name) and `top_share` rounded half-up to 6 decimals.",
    format: { hhi: "decimal(6)", top_issuer: "string", top_share: "decimal(6)" },
    reference: ({ holdings }) => {
      const by = {}; for (const h of holdings) by[h.issuer] = q(h.value).add(by[h.issuer] ?? 0);
      const T = sum(Object.values(by)), names = Object.keys(by).sort();
      const top = names.reduce((a, b) => (by[b].gt(by[a]) ? b : a));
      return { hhi: sum(names.map((k) => by[k].div(T).mul(by[k].div(T)))).toFixed(6), top_issuer: top, top_share: by[top].div(T).toFixed(6) };
    },
    check: ({ holdings }) => { // pairwise expansion: sum over same-issuer pairs of v_i v_j / T^2
      const v = holdings.map((h) => scale(h.value, 2)), T = v.reduce((a, b) => a + b, 0n);
      let n = 0n; const tot = new Map();
      holdings.forEach((a, i) => { tot.set(a.issuer, (tot.get(a.issuer) ?? 0n) + v[i]); holdings.forEach((b, j) => { if (a.issuer === b.issuer) n += v[i] * v[j]; }); });
      const [top, val] = [...tot].sort((a, b) => (a[1] === b[1] ? (a[0] < b[0] ? -1 : 1) : a[1] > b[1] ? -1 : 1))[0];
      return { hhi: fixedDiv(n, T * T, 6), top_issuer: top, top_share: fixedDiv(val, T, 6) };
    },
  },
  {
    family: "correlated-collateral-stress", root_cause: "shared-oracle-shock", count: 2, mandatory: true, difficulty: [3, 4], as_of: "2026-01-19T00:00:00Z",
    make: (g, i) => ({
      oracles: { "feed-A": dec(g.int(150000, 300000), 2), "feed-B": dec(g.int(100, 5000), 2) },
      shocks_bps: i ? { "feed-A": -g.int(10, 35) * 100, "feed-B": -g.int(10, 35) * 100 } : { "feed-A": -g.int(10, 35) * 100 },
      collateral: [{ asset: "X", oracle: "feed-A", amount: dec(g.int(100, 900), 2), lt_bps: 8000 }, { asset: "stX", oracle: "feed-A", amount: dec(g.int(100, 900), 2), lt_bps: 7500 }, { asset: "Y", oracle: "feed-B", amount: dec(g.int(10000, 90000), 2), lt_bps: 7000 }],
      debt_value: dec(g.int(500000, 2500000), 2),
    }),
    prompt: "Collateral is priced by named oracles; several assets can share one. Apply each entry of `shocks_bps` once to its oracle price (new price = price × (10000 + shock) / 10000); an oracle without an entry is unchanged. Health factor = sum(amount × price × lt_bps / 10000) / debt_value. Give `hf_before` and `hf_after`, rounded half-up to 6 decimals, and `shocked_value_loss`: the fall in unweighted collateral value, rounded half-up to 2 decimals.",
    format: { hf_before: "decimal(6)", hf_after: "decimal(6)", shocked_value_loss: "decimal(2)" },
    reference: (x) => {
      const after = Object.fromEntries(Object.entries(x.oracles).map(([k, p]) => [k, q(p).mul(new Q(BigInt(10000 + (x.shocks_bps[k] ?? 0)), 10000n))]));
      const hf = (px) => sum(x.collateral.map((c) => q(c.amount).mul(px[c.oracle]).mul(new Q(BigInt(c.lt_bps), 10000n)))).div(x.debt_value);
      const val = (px) => sum(x.collateral.map((c) => q(c.amount).mul(px[c.oracle])));
      return { hf_before: hf(x.oracles).toFixed(6), hf_after: hf(after).toFixed(6), shocked_value_loss: val(x.oracles).sub(val(after)).toFixed(2) };
    },
    check: (x) => { // per-oracle exposure first, then the shock
      const D = scale(x.debt_value, 2); let b = 0n, a = 0n, loss = 0n;
      for (const o of Object.keys(x.oracles)) {
        const legs = x.collateral.filter((c) => c.oracle === o), p = scale(x.oracles[o], 2), s = BigInt(x.shocks_bps[o] ?? 0);
        const w = legs.reduce((t, c) => t + scale(c.amount, 2) * BigInt(c.lt_bps), 0n), u = legs.reduce((t, c) => t + scale(c.amount, 2), 0n);
        b += w * p * 10000n; a += w * p * (10000n + s); loss += u * p * -s;
      }
      const den = D * 100n * 10000n * 10000n;
      return { hf_before: fixedDiv(b, den, 6), hf_after: fixedDiv(a, den, 6), shocked_value_loss: fixedDiv(loss, 100n * 100n * 10000n, 2) };
    },
  },
  {
    family: "realised-volatility", root_cause: "gap-handling", count: 2, mandatory: true, difficulty: [3, 3], as_of: "2026-01-20T00:00:00Z",
    make: (g, i) => ({ daily_prices: Array.from({ length: 9 }, (_, k) => (i && k === 4 ? null : dec(g.int(9000, 11000), 2))), periods_per_year: 365 }),
    prompt: "`daily_prices` is a daily series; null marks a missing day. Use simple returns r = p[t]/p[t−1] − 1, only where both days are present (never bridge a gap). Compute the sample variance (divide by count − 1) of those returns and annualise: volatility = sqrt(variance × periods_per_year). Give `return_count` and `volatility` rounded half-up to 6 decimals.",
    format: { return_count: "integer", volatility: "decimal(6)" },
    reference: (x) => {
      const p = x.daily_prices, r = [];
      for (let t = 1; t < p.length; t++) if (p[t] !== null && p[t - 1] !== null) r.push(q(p[t]).div(p[t - 1]).sub(1));
      const m = sum(r).div(r.length), v = sum(r.map((a) => a.sub(m).mul(a.sub(m)))).div(r.length - 1);
      return { return_count: r.length, volatility: sqrtFixed(v.mul(x.periods_per_year), 6) };
    },
    check: (x) => { // pairwise-difference identity: s^2 = sum_{i<j}(ri-rj)^2 / (n(n-1)); drift cancels, so use gross returns
      const p = x.daily_prices, r = p.slice(1).map((b, i) => (b && p[i] ? new Q(scale(b, 2), scale(p[i], 2)) : null)).filter(Boolean), n = r.length;
      let s = new Q(0n);
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) { const d = r[i].sub(r[j]); s = s.add(d.mul(d)); }
      const v = s.mul(x.periods_per_year).div(n * (n - 1));
      const e = 10n ** 13n, root = isqrt((v.n * e * e) / v.d); // 13 digits, then round
      return { return_count: n, volatility: fixedDiv(root, e, 6) };
    },
  },
  {
    family: "kinked-rate-model", root_cause: "piecewise-boundary", count: 2, mandatory: true, difficulty: [2, 3], as_of: "2026-01-21T00:00:00Z",
    make: (g, i) => { const supplied = g.int(200, 900) * 100; return { supplied: `${supplied}`, borrowed: `${i ? (supplied * 80) / 100 + g.int(1, supplied / 10) : (supplied * 80) / 100}`, base_bps: g.int(0, 200), slope1_bps: g.int(300, 900), slope2_bps: g.int(5000, 9000), kink_bps: 8000, reserve_factor_bps: 1000 }; },
    prompt: "Utilisation U = borrowed / supplied. At or below the kink the borrow rate is base + slope1 × U / kink; above it the rate is base + slope1 + slope2 × (U − kink) / (1 − kink). Supply rate = borrow rate × U × (1 − reserve factor). All parameters are in basis points. Give `utilisation_bps`, `borrow_rate_bps` and `supply_rate_bps`, each rounded half-up to 4 decimals from exact values.",
    format: { utilisation_bps: "decimal(4)", borrow_rate_bps: "decimal(4)", supply_rate_bps: "decimal(4)" },
    reference: (x) => {
      const B = 10000, U = q(x.borrowed).div(x.supplied), k = new Q(BigInt(x.kink_bps), 10000n);
      const r = U.lte(k) ? q(x.base_bps).add(q(x.slope1_bps).mul(U).div(k)) : q(x.base_bps).add(x.slope1_bps).add(q(x.slope2_bps).mul(U.sub(k)).div(q(1).sub(k)));
      return { utilisation_bps: U.mul(B).toFixed(4), borrow_rate_bps: r.toFixed(4), supply_rate_bps: r.mul(U).mul(new Q(BigInt(B - x.reserve_factor_bps), 10000n)).toFixed(4) };
    },
    check: (x) => { // common denominator S*K*(B-K); min/max form of the kink
      const S = BigInt(x.supplied), W = BigInt(x.borrowed), B = 10000n, K = BigInt(x.kink_bps);
      const lo = W * B < K * S ? W * B : K * S, hi = W * B - lo; // U*B*S split at the kink
      const den = S * K * (B - K);
      const num = BigInt(x.base_bps) * den + BigInt(x.slope1_bps) * lo * (B - K) + BigInt(x.slope2_bps) * hi * K;
      return { utilisation_bps: fixedDiv(W * B, S, 4), borrow_rate_bps: fixedDiv(num, den, 4), supply_rate_bps: fixedDiv(num * W * (B - BigInt(x.reserve_factor_bps)), den * S * B, 4) };
    },
  },
  {
    family: "ordering-invariant-aggregation", root_cause: "median-with-invalid-quotes", count: 1, mandatory: true, difficulty: [2], as_of: "2026-01-22T00:00:00Z",
    make: (g) => ({ quotes: g.shuffle([...Array.from({ length: 5 }, (_, k) => ({ source: `s${k + 1}`, price: dec(g.int(9800, 10200), 2), status: "ok" })), { source: "s6", price: "0.00", status: "ok" }, { source: "s7", price: dec(15000, 2), status: "stale" }]), min_sources: 3 }),
    prompt: "Aggregate `quotes` into one price. Discard any quote whose status is not `ok` or whose price is not above zero. If fewer than `min_sources` remain, abstain with reason `insufficient_sources`. Otherwise give the `median` (mean of the middle two when the count is even) rounded half-up to 4 decimals, `used` (the count) and `spread_bps` = (max − min) / median × 10000 rounded half-up to 4 decimals.",
    format: { median: "decimal(4)", used: "integer", spread_bps: "decimal(4)" },
    reference: (x) => {
      const p = x.quotes.filter((a) => a.status === "ok" && q(a.price).gt(0)).map((a) => q(a.price)).sort((a, b) => a.cmp(b));
      if (p.length < x.min_sources) return { abstain: "insufficient_sources" };
      const h = p.length >> 1, m = p.length % 2 ? p[h] : p[h - 1].add(p[h]).div(2);
      return { median: m.toFixed(4), used: p.length, spread_bps: maxQ(p).sub(minQ(p)).div(m).mul(10000).toFixed(4) };
    },
    check: (x) => { // rank by counting instead of sorting
      const p = x.quotes.filter((a) => a.status === "ok").map((a) => scale(a.price, 2)).filter((v) => v > 0n), n = p.length;
      if (n < x.min_sources) return { abstain: "insufficient_sources" };
      const kth = (k) => p.find((v) => p.filter((u) => u < v).length <= k && p.filter((u) => u <= v).length > k);
      const m2 = n % 2 ? 2n * kth((n - 1) / 2) : kth(n / 2 - 1) + kth(n / 2);
      let lo = p[0], hi = p[0]; for (const v of p) { if (v < lo) lo = v; if (v > hi) hi = v; }
      return { median: fixedDiv(m2, 200n, 4), used: n, spread_bps: fixedDiv((hi - lo) * 20000n, m2, 4) };
    },
  },
];
