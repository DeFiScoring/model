// The deterministic classifier. `assess` reads the state and changes nothing.
//
//   at        the decision time T. Only slots first delivered by T take part.
//   known_by  K >= T. K = T is the verdict as it was. K > T recomputes the same
//             decision with the contents as corrected by K. Delivery faults
//             (silence, delay, a missing answer) are always judged as of T,
//             because a later backfill does not undo an outage.
//
// Order of explanations: chain, shared upstream, provider, model, real change.
// Each one needs positive evidence. When a rival explanation cannot be ruled
// out, the verdict is `unknown` (evidence exists but conflicts) or
// `insufficient_evidence` (something needed is absent), and names the rivals.
import { compare, digest } from "../../lib/canonical.mjs";
import { iso, ppm } from "./observation.mjs";
import { contentAt, finalityAt, lastSlot, LIMITS } from "./state.mjs";
import { center } from "./robust.mjs";

export const CATEGORIES = Object.freeze(["none", "provider_incident", "chain_incident", "model_revision", "shared_upstream_failure", "legitimate_change", "insufficient_evidence", "unknown"]);
export const ABSTAINED = Object.freeze(["insufficient_evidence", "unknown"]);
/** Faults that need a contrast: the record alone cannot say whose fault it is. */
const NEEDS_CONTRAST = new Set(["outage", "outage_partial", "missing_data", "block_lag", "source_delay", "delayed_indexing"]);
/** First match names the cause. */
const CAUSES = ["outage", "outage_partial", "missing_data", "timestamp_error", "schema_change", "unit_change", "identity_conflict", "missing_metadata", "block_lag", "source_delay", "delayed_indexing", "conflicting_revision", "historical_correction", "incomplete", "precision_change", "stale_feed", "diverging", "duplicate_delivery"];

const cite = (c, role) => ({ id: c.id, digest: c.digest, role });
const uniq = (xs) => [...new Set(xs)].sort(compare);

export function assess(S, net, { at: T, known_by: K = T, calibration, config }) {
  const cal = calibration.subjects[S.key], netCal = calibration.networks[S.network], hold = config.hold_ticks * config.tick_ms;
  const lineage = (kind, name) => calibration.upstreams[`${S.network}|${kind}:${name}`] ?? null;
  const chain = readChain(net, netCal, lineage, { T, K, hold });
  const base = { schema: "dsi.anomaly-verdict/1", subject: S.key, at: iso(T), known_by: iso(K), calibration: calibration.digest };
  const done = (v) => finish(base, v);
  if (!cal || !cal.unit) return done({ category: "insufficient_evidence", cause: cal ? "unit_not_established" : "no_calibration", alternatives: rivals(), evidence: newest(S, T, K), findings: [], features: {} });

  const views = Object.keys(cal.providers).sort(compare).map((p) => readProvider(p, S.providers[p], cal, net, chain, { T, K, hold, config, group: lineage("provider", p) }));
  const features = Object.fromEntries(views.map((v) => [v.p, v.features]));
  const findings = [];

  // 1. The chain.
  const hit = chain.reorgs.map((r) => ({ r, by: views.flatMap((v) => v.orphaned.filter((o) => r.orphaned.includes(o.block.hash))) })).find((x) => x.by.length);
  if (hit) {
    const evidence = [...hit.r.evidence, ...hit.by.slice(0, 8).map((o) => cite(o, "orphaned_reading"))], broke = chain.finalized.find((f) => hit.r.orphaned.includes(f.hash));
    if (hit.r.confirmed) findings.push({ category: "chain_incident", cause: broke ? "finalized_block_replaced" : "reorganization", certainty: hit.r.linked ? "high" : "limited", evidence: broke ? [...evidence, broke.evidence] : evidence });
    else findings.push({ category: "insufficient_evidence", cause: "unconfirmed_reorganization", alternatives: ["chain_incident", "provider_incident"], evidence });
  }
  if (chain.stalled) findings.push({ category: "chain_incident", cause: "chain_halt", certainty: chain.stalled.groups.length > 2 ? "high" : "limited", evidence: chain.stalled.evidence });
  else if (chain.finality) findings.push({ category: "chain_incident", cause: "finality_stall", certainty: chain.finality.groups.length > 2 ? "high" : "limited", evidence: chain.finality.evidence });

  // 2. Values: which independent groups agree now, and did the same split exist one reading earlier?
  const usable = views.filter((v) => v.usable && !v.faults.length);
  const now = agreement(usable, 0, cal.divergence_ppm), before = agreement(usable, 1, cal.divergence_ppm);
  // An unknown format is harmless while independent sources confirm the value. It never confirms anything itself.
  for (const v of views) if (v.format.length) {
    if (now.center !== null && v.raw !== null && Math.abs(ppm(v.raw, now.center)) <= cal.divergence_ppm) v.features.format = "confirmed_by_others"; else v.faults.push(...v.format);
  }
  if (now.center !== null) for (const v of now.apart) {
    if (!before.apart.some((x) => x.p === v.p)) continue; // one reading apart may only be a different read time
    const model = v.modelChanged;
    v.outlier = true;
    if (model) v.modelOnly = true;
    else v.faults.push({ cause: v.frozen ? "stale_feed" : "diverging", evidence: [cite(v.newest, "outlier"), ...now.with.map((w) => cite(w.newest, "agreeing_source"))] });
  }

  // 3. Faults, unless the chain itself stopped: then silence and lag are expected.
  const faulty = chain.stalled ? [] : views.filter((v) => v.faults.length);
  const well = views.filter((v) => !v.faults.length && (v.usable || v.quiet || v.format.length)), wellGroups = uniq(well.map((v) => v.group).filter(Boolean));
  if (faulty.length) findings.push(...blame(faulty, views, wellGroups, chain));

  // 4. Model revisions and real changes.
  const agreed = now.center !== null ? now.with : usable, moved = agreed.filter((v) => v.moved !== 0 && !v.modelChanged), still = agreed.filter((v) => v.moved === 0 && !v.modelChanged);
  const revised = usable.filter((v) => v.modelChanged && (v.moved !== 0 || v.modelOnly || v.overlap));
  const groupsOf = (vs) => uniq(vs.map((v) => v.group).filter(Boolean));
  const upWith = groupsOf(moved.filter((v) => v.moved > 0)), downWith = groupsOf(moved.filter((v) => v.moved < 0)), movers = upWith.length >= downWith.length ? upWith : downWith;
  if (revised.length) {
    const evidence = [...revised.flatMap((v) => [cite(v.newest, "new_model"), ...v.modelEvidence]), ...still.concat(moved).map((v) => cite(v.newest, "unchanged_model"))];
    if (movers.length >= 1 && !still.length) findings.push({ category: "unknown", cause: "model_and_level_changed", alternatives: ["legitimate_change", "model_revision"], evidence });
    else if (still.some((v) => v.group) || revised.every((v) => v.overlap)) findings.push({ category: "model_revision", cause: "model_revision", certainty: still.some((v) => v.group) && revised.some((v) => v.overlap) ? "high" : "limited", providers: revised.map((v) => v.p), evidence });
    else findings.push({ category: "unknown", cause: "model_change_not_separated", alternatives: ["legitimate_change", "model_revision"], evidence });
  } else if (moved.length) {
    const evidence = moved.flatMap((v) => [cite(v.newest, "moved"), cite(v.prior.at(-1), "earlier_level")]);
    if (movers.length >= 2 && now.center !== null) findings.push({ category: "legitimate_change", cause: "independent_agreement", certainty: movers.length > 2 ? "high" : "limited", evidence, direction: movers === upWith ? "up" : "down" });
    else if (groupsOf(usable).length < 2) findings.push({ category: "insufficient_evidence", cause: usable.length > 1 ? "dependent_observations" : "single_source", alternatives: ["legitimate_change", "provider_incident"], evidence });
  }
  if (now.center === null && now.split && before.split) findings.push({ category: "unknown", cause: "conflicting_sources", alternatives: ["legitimate_change", "provider_incident"], evidence: usable.map((v) => cite(v.newest, "conflicting_reading")) });

  // 5. Nothing usable, or no scale to judge a change by.
  if (!findings.length) {
    if (!usable.length && !views.some((v) => v.quiet)) findings.push({ category: "insufficient_evidence", cause: "no_usable_reading", alternatives: rivals(), evidence: newest(S, T, K) });
    else if (usable.length && !usable.some((v) => v.sufficient)) findings.push({ category: "insufficient_evidence", cause: "insufficient_history", alternatives: rivals(), evidence: usable.map((v) => cite(v.newest, "reading")) });
  }
  const rank = (f) => (f.category === "chain_incident" ? 0 : f.cause === "unconfirmed_reorganization" ? 1 : f.category === "shared_upstream_failure" ? 2 : f.from_faults ? 3 : f.category === "model_revision" || f.cause.startsWith("model_") ? 4 : f.category === "unknown" ? 5 : 6);
  findings.sort((a, b) => rank(a) - rank(b) || compare(a.cause, b.cause));
  const valid = now.center !== null ? now.with : usable.length && !now.split && !findings.some((f) => ABSTAINED.includes(f.category)) ? usable : [];
  const best = valid.reduce((a, v) => (a === null || v.eff > a.eff ? v : a), null);
  const valid_now = best && { value: best.newest.value, unit: best.newest.unit, effective_at: iso(best.eff), provider: best.p, id: best.newest.id, digest: best.newest.digest };
  const top = findings[0] ?? { category: "none", cause: null, evidence: views.filter((v) => v.newest).map((v) => cite(v.newest, "reading")) };
  const provisional = top.category !== "none" && usable.some((v) => finalityAt(v.newest, K) !== "finalized");
  return done({ ...top, findings: findings.slice(1), features, provisional, valid_now: valid_now ?? null });
}
const rivals = () => ["chain_incident", "legitimate_change", "model_revision", "provider_incident", "shared_upstream_failure"];
const newest = (S, T, K) => Object.keys(S.providers).sort(compare).flatMap((p) => { const s = S.providers[p].slots, i = lastSlot(s, T), c = i < 0 ? null : contentAt(s[i], K); return c ? [cite(c, "reading")] : []; });

function finish(base, v) {
  const clean = (f) => { const seen = new Set(), evidence = f.evidence.filter((e) => { const k = `${e.id}|${e.role}`; if (seen.has(k)) return false; seen.add(k); return true; }).slice(0, 32); return { category: f.category, cause: f.cause, providers: f.providers ?? [], certainty: ABSTAINED.includes(f.category) || f.category === "none" ? null : f.certainty ?? "limited", alternatives: f.alternatives ?? [], evidence }; };
  const body = { ...base, ...clean(v), direction: v.direction ?? null, provisional: v.provisional ?? false, findings: v.findings.map(clean), features: v.features, valid_now: v.valid_now ?? null };
  return { ...body, digest: digest(body) };
}

/** Heads, stalls, finality and reorganizations as known. Two reports count twice only with two upstreams. */
function readChain(net, cal, lineage, { T, K, hold }) {
  const out = { head: null, advancing: [], stalled: null, finality: null, reorgs: [], finalized: [] };
  out.headAt = (t) => { let best = null; for (const s of Object.values(net?.sources ?? {})) { const h = s.head.findLast((x) => x.known <= t); if (h && (best === null || h.block.number > best.block.number)) best = h; } return best && { number: best.block.number, evidence: cite(best, "chain_head") }; };
  if (!net) return out;
  const stalled = [], late = [];
  for (const s of Object.keys(net.sources).sort(compare)) {
    const group = lineage("source", s), { head, finalized } = net.sources[s];
    const h = head.findLast((x) => x.known <= T), f = finalized.findLast((x) => x.known <= T);
    for (const x of finalized) if (x.known <= K) out.finalized.push({ hash: x.block.hash, evidence: cite(x, "finalized_mark") });
    if (!h) continue;
    if (out.head === null || h.block.number > out.head.number) out.head = { number: h.block.number, evidence: cite(h, "chain_head") };
    const polled = h.seen.findLast((t) => t <= T);
    if (group === null || cal?.stall_ms === null || cal === undefined || T - polled > cal.stall_ms) continue;
    const row = { group, evidence: cite(h, "chain_head") };
    if (T - h.known > cal.stall_ms) stalled.push(row); else out.advancing.push(row);
    if (f && cal.finality_lag !== null && h.block.number - f.block.number > cal.finality_lag) late.push({ group, evidence: [cite(h, "chain_head"), cite(f, "finalized_mark")] });
  }
  const groups = (xs) => uniq(xs.map((x) => x.group));
  if (groups(stalled).length >= 2 && !out.advancing.length) out.stalled = { groups: groups(stalled), evidence: stalled.map((x) => x.evidence) };
  if (groups(late).length >= 2) out.finality = { groups: groups(late), evidence: late.flatMap((x) => x.evidence) };
  // Reports of one reorganization are joined by the new block and the ancestor.
  const by = new Map();
  for (const r of net.reorgs) if (r.known <= K && r.eff <= T && T - r.eff <= hold) { const k = `${r.block.hash}|${r.ancestor}`; (by.get(k) ?? by.set(k, []).get(k)).push(r); }
  for (const rs of by.values()) {
    const linked = rs.some((r) => r.basis === "linked"), g = uniq(rs.map((r) => lineage("source", r.source)).filter(Boolean));
    out.reorgs.push({ orphaned: uniq(rs.flatMap((r) => r.orphaned)), linked, confirmed: linked || g.length >= 2, evidence: rs.map((r) => cite(r, linked && r.basis === "linked" ? "linked_reorganization" : "reported_reorganization")) });
  }
  // Every confirmed orphan stays unusable, also after the event stopped being the explanation.
  out.gone = new Set(); const all = new Map();
  for (const r of net.reorgs) if (r.known <= K && r.eff <= T) for (const h of r.orphaned) { const x = all.get(h) ?? all.set(h, { linked: false, groups: new Set() }).get(h); x.linked ||= r.basis === "linked"; const g = lineage("source", r.source); if (g) x.groups.add(g); }
  for (const [h, x] of all) if (x.linked || x.groups.size >= 2) out.gone.add(h);
  return out;
}

function readProvider(p, P, cal, net, chain, { T, K, hold, config, group }) {
  const c = cal.providers[p], v = { p, group, faults: [], format: [], orphaned: [], usable: false, sufficient: c.sufficient, moved: 0, modelChanged: false, overlap: false, modelEvidence: [], prior: [], frozen: false, features: {} };
  const fault = (cause, evidence) => v.faults.push({ cause, evidence });
  const slots = [];
  if (P) { // Newest first. Times without a value do not use up the window, so a quiet spell keeps its earlier level.
    let i = lastSlot(P.slots, T), values = 0;
    for (let n = 0; i >= 0 && n < LIMITS.scan && values <= config.window; i--, n++) { const s = P.slots[i], first = contentAt(s, T); if (first) { const x = { s, first, c: contentAt(s, K) }; slots.push(x); if (x.c.n !== null) values++; } }
  }
  const top = slots[0], arrived = top ? Math.max(...slots.map((x) => x.first.known), ...[...P.repeats, ...P.suspects].map((x) => x.known).filter((t) => t <= T)) : null;
  if (!top || (c.silence_ms !== null && T - arrived > c.silence_ms)) {
    const other = net?.deliveries[p]?.findLast((t) => t <= T) ?? 0;
    if (!top) v.features = { delivered: false };
    fault(arrived !== null && T - other <= (c.silence_ms ?? 0) ? "outage_partial" : "outage", [...(top ? [cite(top.first, "last_delivery")] : []), ...(chain.head ? [chain.head.evidence] : [])]);
    if (!top) return v;
  }
  const recent = (x) => x.known <= T && T - x.known <= hold;
  v.newest = top.c; v.eff = top.s.eff;
  const failed = slots.slice(0, 2).filter((x) => x.first.status === "missing" || x.first.status === "unavailable");
  if (failed.length === 2) fault("missing_data", failed.map((x) => cite(x.first, "failed_reading")));
  const late = P.suspects.filter((x) => recent(x) && x.known > top.first.known); // a good reading afterwards ends it
  if (late.length) fault("timestamp_error", late.slice(-4).map((x) => cite(x, "impossible_time")));
  const b = top.c.block;
  if (b && c.block_skew_ms !== null && Math.abs(top.s.eff - b.time) > c.block_skew_ms) fault("timestamp_error", [cite(top.c, "time_disagrees_with_block")]);
  if (c.schemas.length && !c.schemas.includes(top.c.schema)) v.format.push({ cause: "schema_change", evidence: [cite(top.c, "unknown_schema"), ...slots.filter((x) => c.schemas.includes(x.c.schema)).slice(0, 1).map((x) => cite(x.c, "known_schema"))] });
  if (top.c.unit !== cal.unit) fault("unit_change", [cite(top.c, "other_unit")]);
  if (top.c.protocol === null) fault("missing_metadata", [cite(top.c, "protocol_missing")]);
  else if (cal.protocol !== null && top.c.protocol !== cal.protocol) fault("identity_conflict", [cite(top.c, "other_protocol")]);
  const silent = v.faults.some((f) => f.cause.startsWith("outage"));
  // How far behind it was when it last answered, not how far behind the answer is by now.
  const seen = chain.headAt(arrived), lag = b && seen ? Math.max(0, seen.number - b.number) : null, source = top.first.collected - top.s.eff, index = top.first.known - top.first.collected;
  if (!silent) {
    if (lag !== null && c.block_lag !== null && lag > c.block_lag && index <= (c.index_delay_ms ?? Infinity)) fault("block_lag", [cite(top.c, "behind_head"), seen.evidence]);
    if (c.source_delay_ms !== null && source > c.source_delay_ms && !v.faults.some((f) => f.cause === "timestamp_error")) fault("source_delay", [cite(top.first, "old_when_read")]);
    if (c.index_delay_ms !== null && index > c.index_delay_ms) fault("delayed_indexing", [cite(top.first, "late_after_collection")]);
  }
  for (const x of P.conflicts.filter(recent).slice(-2)) fault("conflicting_revision", [{ ...x.a, role: "first_answer" }, { ...x.b, role: "second_answer" }]);
  if (top.c.complete_ppm !== null && c.complete_ppm !== null && top.c.complete_ppm < c.complete_ppm) fault("incomplete", [cite(top.c, "partial_reading")]);
  // Coarser rounding matters only when one rounding step could look like a disagreement.
  if (c.decimals !== null && top.c.n !== null && top.c.decimals < c.decimals && 2 * Math.abs(ppm(top.c.n + 10n ** BigInt(18 - top.c.decimals), top.c.n)) > (cal.divergence_ppm ?? 0)) fault("precision_change", [cite(top.c, "other_precision")]);
  const repeats = P.repeats.filter(recent);
  if (repeats.length >= config.repeat_limit) fault("duplicate_delivery", repeats.slice(-4).map((x) => cite(x, "repeat")));

  // Corrections known by T, and what they changed.
  for (const { s } of slots) {
    const revs = s.revs.filter((x) => x.known <= T).sort((x, y) => x.rev - y.rev);
    for (let i = 1; i < revs.length; i++) {
      const [old, neu] = [revs[i - 1], revs[i]];
      if (old.n === null || neu.n === null || (old.block && chain.gone?.has(old.block.hash)) || Math.max(old.known, neu.known) < T - hold) continue;
      const size = Math.abs(ppm(neu.n, old.n)), pair = [cite(old, "first_value"), cite(neu, "corrected_value")];
      if (c.move_ppm === null || size <= c.move_ppm) continue;
      if (old.model !== neu.model) { v.overlap = true; v.modelEvidence.push(cite(old, "same_time_old_model"), cite(neu, "same_time_new_model")); } else fault("historical_correction", pair);
    }
    for (const r of s.revs) if (r.known <= K && r.block && chain.reorgs.some((x) => x.orphaned.includes(r.block.hash))) v.orphaned.push(r);
  }
  const old = P.outside.filter(recent);
  if (old.length) fault("historical_correction", old.slice(-4).map((x) => cite(x, "correction_older_than_history")));

  const valued = slots.filter((x) => x.c.n !== null && x.c.unit === cal.unit && (!c.schemas.length || c.schemas.includes(x.c.schema)) && !(x.c.block && chain.gone?.has(x.c.block.hash)));
  v.readings = valued.map((x) => x.c);
  const lead = valued[0], models = valued.map((x) => x.c.model), change = models.findIndex((m) => m !== models[0]);
  if (lead) {
    v.newest = lead.c; v.eff = lead.s.eff; v.prior = valued.slice(1).map((x) => x.c).reverse(); v.usable = true;
    v.modelChanged = change > 0 || slots.some((x) => x.s.revs.some((r) => r.known <= K && r.model !== null && models[0] !== null && r.model !== models[0]));
    v.modelChanged ||= lead.c.model !== null && c.models.length > 0 && !c.models.includes(lead.c.model); // no calibration for this model yet
    if (change > 0) v.modelEvidence.unshift(cite(valued[change].c, "last_old_model"));
    if (v.prior.length >= config.window && c.move_ppm !== null) { const d = ppm(lead.c.n, center(v.prior.map((x) => x.n), config.estimator)); v.features.deviation_ppm = d; v.moved = Math.abs(d) > c.move_ppm ? Math.sign(d) : 0; }
    else v.sufficient = false;
    v.frozen = valued.length >= config.frozen && valued.slice(0, config.frozen).every((x) => x.c.n === lead.c.n);
  }
  if (top.first.status === "no_activity") v.quiet = true;
  if (v.format.length) { v.usable = false; v.newest = top.c; v.raw = top.c.unit === cal.unit ? top.c.n : null; }
  Object.assign(v.features, { age_ms: T - top.s.eff, since_delivery_ms: T - arrived, block_lag: lag, source_delay_ms: source, index_delay_ms: index, complete_ppm: top.c.complete_ppm, revision: top.c.rev, schema: top.c.schema, repeats: repeats.length, readings: valued.length, limit_ppm: c.move_ppm });
  return v;
}

/** The largest agreeing set of independent groups. It needs two groups and more than half of all groups. */
function agreement(vs, back, tol) {
  const rows = vs.filter((v) => v.readings.length > back).map((v) => ({ v, n: v.readings[back].n })), none = { center: null, with: [], apart: [], split: false };
  if (tol === null || !rows.length) return none;
  const near = (a, b) => Math.abs(ppm(a, b)) <= tol, all = new Set(rows.map((r) => r.v.group).filter(Boolean));
  let best = none, size = 0, rival = false;
  for (const c of [...rows].sort((a, b) => (a.n < b.n ? -1 : a.n > b.n ? 1 : compare(a.v.p, b.v.p)))) {
    const inside = rows.filter((r) => near(r.n, c.n)), groups = new Set(inside.map((r) => r.v.group).filter(Boolean)).size;
    if (groups > size) { size = groups; rival = false; best = { center: c.n, with: inside.map((r) => r.v), apart: rows.filter((r) => !near(r.n, c.n)).map((r) => r.v), split: false }; }
    else if (groups === size && best.center !== null && !near(c.n, best.center)) rival = true;
  }
  const split = rows.some((a) => rows.some((b) => a.v.group !== b.v.group && !near(a.n, b.n)));
  return size >= 2 && size * 2 > all.size && !rival ? best : { ...none, split };
}

function blame(faulty, views, wellGroups, chain) {
  const causeOf = (v) => CAUSES.find((c) => v.faults.some((f) => f.cause === c));
  const evidence = (vs) => vs.flatMap((v) => v.faults.flatMap((f) => f.evidence)), contrast = views.filter((v) => !v.faults.length && v.usable).map((v) => cite(v.newest, "healthy_source"));
  const groups = uniq(faulty.map((v) => v.group).filter(Boolean)), needs = faulty.some((v) => NEEDS_CONTRAST.has(causeOf(v))), moving = chain.advancing.filter((h) => !groups.includes(h.group));
  const providers = faulty.map((v) => v.p), out = (x) => [{ from_faults: true, providers, evidence: [...evidence(faulty), ...contrast], ...x }];
  if (faulty.every((v) => causeOf(v) === "missing_metadata") && !wellGroups.length) return out({ category: "insufficient_evidence", cause: "missing_metadata", alternatives: ["provider_incident", "shared_upstream_failure"] });
  if (needs && !wellGroups.length && !moving.length) return out({ category: "insufficient_evidence", cause: "no_independent_contrast", alternatives: ["chain_incident", "provider_incident", "shared_upstream_failure"] });
  if (faulty.length > 1 && faulty.some((v) => v.group === null)) return out({ category: "unknown", cause: "lineage_unknown", alternatives: ["provider_incident", "shared_upstream_failure"] });
  if (groups.length > 1 && !wellGroups.length && faulty.every((v) => causeOf(v) === "historical_correction")) return out({ category: "unknown", cause: "all_sources_restated", alternatives: ["legitimate_change", "provider_incident", "shared_upstream_failure"] });
  if (groups.length > 1 && !wellGroups.length) return out({ category: "unknown", cause: "all_sources_failed", alternatives: ["chain_incident", "provider_incident", "shared_upstream_failure"] });
  const found = [], extra = wellGroups.length ? contrast : moving.map((h) => h.evidence), certainty = wellGroups.length >= 2 ? "high" : "limited";
  for (const g of groups.length ? groups : [null]) {
    const mine = faulty.filter((v) => v.group === g), members = g === null ? mine : views.filter((v) => v.group === g), causes = uniq(mine.map(causeOf));
    if (g !== null && members.length > 1 && mine.length === members.length && causes.length === 1) found.push({ from_faults: true, category: "shared_upstream_failure", cause: causes[0], providers: mine.map((v) => v.p), certainty, evidence: [...evidence(mine), ...extra] });
    else for (const v of mine) found.push({ from_faults: true, category: "provider_incident", cause: causeOf(v), providers: [v.p], certainty, evidence: [...evidence([v]), ...extra] });
  }
  return found;
}
