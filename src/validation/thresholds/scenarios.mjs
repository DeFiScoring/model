// Small portfolios that each show one rule, for both model versions: exact
// ties, their neighbours, missing data, late corrections and a change of
// method. Every case is invented. `exact` comes from reference.mjs; a case
// without one records what the product does, so that two commits can be compared.
import { asKnown } from "../point-in-time.mjs";
import { compare } from "../kernel/canonical.mjs";
import { PENALTY, baseScore, portfolioPillar } from "./reference.mjs";

export const VERSIONS = Object.freeze(["2026.11", "2026.12"]);
const usd = (cents) => cents / 100;
/** tops: priced positions in cents, or null when the list is missing. */
const portfolio = (total, tops, chains = 1) => ({ success: true, portfolioFiat: usd(total), activeChains: chains, totalTokens: tops?.length ?? 0, chains: [{ tokens: (tops ?? []).map((c) => ({ valueFiat: c === null ? null : usd(c) })) }] });
const want = (top, total) => (model) => baseScore([50, portfolioPillar(top, total, 1), 50, 50, 50]) - (PENALTY[model](top, total) ? 50 : 0);

const P = (id, top, total, what) => ({ id, what, input: { portfolio: portfolio(total, [top]), defiByChain: [] }, exact: want(top, total) });
const LIMITS = [
  P("below-80", 7_999, 10_000, "$79.99 of $100: one cent below the limit"), P("at-80", 8_000, 10_000, "$80 of $100: on the limit, no penalty"), P("above-80", 8_001, 10_000, "$80.01 of $100: one cent above; 2026.11 starts later, at 80.05%"),
  P("at-80.05", 16_010, 20_000, "$160.10 of $200: 2026.11 rounds the share to three decimals and does not say which way"), P("above-80.05", 16_011, 20_000, "one cent more"),
  P("huge-above-80", 800_000_000_001, 1_000_000_000_000, "one cent above 80% of $10bn"),
];
// What a caller passes when something was not observed.
const lending = (healthFactor) => [{ chain: "c0", protocols: [{ protocol: "morpho-blue", hasPosition: true, healthFactor }] }];
const MISSING = [
  { id: "portfolio-not-read", what: "no portfolio, one lending position", input: { portfolio: { success: false }, defiByChain: lending(1.6) }, exact: null },
  { id: "positions-not-listed", what: "$100 in total and no list of positions: scored as one position of 100%", input: { portfolio: portfolio(10_000, null), defiByChain: [] }, exact: want(10_000, 10_000) },
  { id: "position-without-price", what: "$70 of $100 is priced and one more position has no price: the share ignores it", input: { portfolio: portfolio(10_000, [7_000, null]), defiByChain: [] }, exact: want(7_000, 10_000) },
  { id: "debt-without-health-factor", what: "a Morpho borrower whose health factor could not be read", input: { portfolio: portfolio(10_000, [5_000]), defiByChain: lending(null) }, exact: null },
];
// A price was published, then corrected three days later. A score for the first day may use only the first value.
const seen = (value, known_at, revision) => ({ id: `r${revision}`, entity: "wallet", field: "top_cents", value, unit: "USD-cent", as_of: "2026-03-01T00:00:00Z", known_at, source: "synthetic", revision });
const READINGS = [seen(8_000, "2026-03-01T00:01:00Z", 0), seen(8_010, "2026-03-04T00:00:00Z", 1)];
const PAST = [["on-the-day", "2026-03-01T12:00:00Z"], ["after-the-correction", "2026-03-04T12:00:00Z"]].map(([id, known_by]) => {
  const top = asKnown(READINGS, { entity: "wallet", field: "top_cents", as_of: "2026-03-01T12:00:00Z", known_by }).value;
  return P(`revision-${id}`, top, 10_000, `1 March as known at ${known_by}: $${usd(top).toFixed(2)} of $100`);
});

export const SCENARIOS = Object.freeze([...LIMITS, ...MISSING, ...PAST]);

/** The product's score for each scenario and version. */
export async function runScenarios(p) {
  const rows = [];
  for (const s of SCENARIOS) for (const model of VERSIONS) {
    const r = await p.computeWalletScore({}, `0x${"0".repeat(40)}`, structuredClone(s.input), { model, now: 0 }), exact = s.exact ? s.exact(model) : null;
    rows.push({ id: s.id, model, score: r.score, exact, agrees: exact === null ? null : r.score === exact, coverage: r.coverage ?? null });
  }
  return rows;
}
/** Portfolios whose score depends on the version. A score is comparable only with one of the same version. */
export const versionMigrations = (rows) => [...new Set(rows.map((r) => r.id))].flatMap((id) => {
  const [a, b] = VERSIONS.map((m) => rows.find((r) => r.id === id && r.model === m));
  return a.score === b.score ? [] : [{ id, [a.model]: a.score, [b.model]: b.score }];
});
/** Scores that differ between two commits under one version label: the method changed and its name did not. */
export const changedUnderOneVersion = (before, after) => after.flatMap((r) => {
  const old = before.find((x) => x.id === r.id && x.model === r.model);
  return old && old.score !== r.score ? [{ id: r.id, model: r.model, before: old.score, after: r.score }] : [];
}).sort((a, b) => compare(a.id + a.model, b.id + b.model));

/** The smallest portfolio with a wrong band exactly on each limit, or null up to max_cents. */
export function minimalTies(p, { max_cents }) {
  return Object.fromEntries([40, 60, 80, 95].map((l) => {
    for (let total = 20; total <= max_cents; total += 20) {
      const top = (total / 20) * (l / 5), got = p.pillarPortfolioHealth(portfolio(total, [top])).value, exact = portfolioPillar(top, total, 1);
      if (got !== exact) return [l, { top_cents: top, total_cents: total, pillar: got, exact }];
    }
    return [l, null];
  }));
}
