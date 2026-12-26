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

export function assess(S, net, { at: T, known_by: K = T, calibration, config, gaps = {} }) {
  const cal = calibration.subjects[S.key], netCal = calibration.networks[S.network], hold = config.hold_ticks * config.tick_ms;
  const kin = kinship(S, net, calibration, { K, gaps }), lineage = (kind, name) => kin(T).group(`${kind}:${name}`);
  const heights = Object.keys(cal?.providers ?? {}).flatMap((p) => { const x = heightOf(S.providers[p], T), group = lineage("provider", p); return x && group ? [{ group, number: x.block.number, evidence: cite(x, "higher_block") }] : []; });
  const chain = readChain(net, netCal, kin, heights, { T, K, hold, floor: config.lag_floor_blocks, missed: config.finality_missed, gaps });
  const base = { schema: "dsi.anomaly-verdict/1", subject: S.key, at: iso(T), known_by: iso(K), calibration: calibration.digest };
  const done = (v) => finish(base, v);
  if (!cal || !cal.unit || !cal.protocol) return done({ category: "insufficient_evidence", cause: !cal ? "no_calibration" : cal.unit ? "protocol_not_established" : "unit_not_established", alternatives: rivals(), evidence: newest(S, T, K), findings: [], features: {} });

  const views = Object.keys(cal.providers).sort(compare).map((p) => readProvider(p, S.providers[p], cal, net, chain, { T, K, hold, config, gaps, group: lineage("provider", p) }));
  const features = Object.fromEntries(views.map((v) => [v.p, v.features]));
  const findings = [];

  // 1. The chain.
  const orphaned = views.flatMap((v) => v.orphaned), proven = orphaned.filter((o) => chain.gone.has(o.block.hash)), touched = proven.length ? proven : orphaned;
  if (touched.length) {
    const hashes = new Set(touched.map((o) => o.block.hash)), reports = chain.reorgs.filter((x) => x.orphaned.some((h) => hashes.has(h))), linked = reports.some((x) => x.basis === "linked");
    const evidence = [...reports.slice(0, 8).map((x) => cite(x, x.basis === "linked" ? "linked_reorganization" : "reported_reorganization")), ...touched.slice(0, 8).map((o) => cite(o, "orphaned_reading"))];
    const broke = chain.finalized.find((f) => chain.gone.has(f.hash) && reports.some((x) => x.orphaned.includes(f.hash)));
    if (proven.length) findings.push({ category: "chain_incident", cause: broke ? "finalized_block_replaced" : "reorganization", certainty: linked ? "high" : "limited", evidence: broke ? [...evidence, broke.evidence] : evidence });
    else findings.push({ category: "insufficient_evidence", cause: "unconfirmed_reorganization", alternatives: ["chain_incident", "provider_incident"], evidence });
  }
  if (chain.stalled) findings.push({ category: "chain_incident", cause: "chain_halt", certainty: chain.stalled.groups.length > 2 ? "high" : "limited", evidence: chain.stalled.evidence });
  else if (chain.finality && !chain.finality.sure) findings.push({ category: "insufficient_evidence", cause: "finality_rhythm_not_established", alternatives: ["chain_incident"], evidence: chain.finality.evidence });
  else if (chain.finality?.alone) findings.push({ category: "insufficient_evidence", cause: "finality_seen_by_one_source", alternatives: ["chain_incident", "provider_incident"], evidence: chain.finality.evidence });
  else if (chain.finality) findings.push({ category: "chain_incident", cause: "finality_stall", certainty: chain.finality.groups.length > 2 ? "high" : "limited", evidence: chain.finality.evidence });
  if (chain.conflict) findings.push({ category: "unknown", cause: "chain_state_conflict", alternatives: ["chain_incident", "provider_incident"], evidence: chain.conflict });

  // 2. Values. Readings are compared at one common time, so a source that reads
  // less often is not blamed for what happened since its last reading.
  const least = BigInt(cal.least_base), usable = views.filter((v) => v.usable && !v.faults.length), half = config.tick_ms / 2, known = new Map();
  const at = (t) => known.get(t) ?? known.set(t, agreement(usable, t, half, cal)).get(t);
  const times = [...new Set(usable.flatMap((v) => v.readings.map((x) => x.eff)))].sort((a, b) => b - a), shared = times.find((t) => at(t).groups >= 2);
  const now = at(shared ?? times[0] ?? 0), before = at((shared === undefined ? undefined : times.find((t) => t < shared - half && at(t).groups >= 2)) ?? -1), current = shared !== undefined && times[0] - shared <= half;
  // An unknown format is harmless while independent sources confirm the value. It never confirms anything itself.
  for (const v of views) if (v.format.length) {
    const there = at(v.eff);
    if (v.raw !== null && there.center !== null && Math.abs(ppm(level(v.raw, cal.providers[v.p]), there.center, least)) <= cal.divergence_ppm) v.features.format = "confirmed_by_others"; else v.faults.push(...v.format);
  }
  for (const v of usable) {
    const [a, b] = v.readings, there = at(a.eff);
    if (!b || !there.apart.includes(v) || !at(b.eff).apart.includes(v)) continue; // one reading apart may only be a different read time
    if (v.modelChanged) v.modelOnly = true;
    else v.faults.push({ cause: v.frozen ? "stale_feed" : "diverging", evidence: [cite(v.newest, "outlier"), ...there.with.map((w) => cite(there.used.get(w), "agreeing_source"))] });
  }

  // 3. Faults. When the chain itself stopped, silence, lag and unchanged values are expected.
  if (chain.stalled) for (const v of views) v.faults = v.faults.filter((f) => !NEEDS_CONTRAST.has(f.cause) && f.cause !== "stale_feed" && !f.by_block);
  const faulty = views.filter((v) => v.faults.length);
  const well = views.filter((v) => !v.faults.length && (v.usable || v.quiet || v.format.length)), wellGroups = uniq(well.map((v) => v.group).filter(Boolean));
  if (faulty.length) findings.push(...blame(faulty, views, wellGroups, chain));

  // 4. Model revisions and real changes.
  const agreed = now.center !== null ? now.with.filter((v) => !v.faults.length) : usable.filter((v) => !v.faults.length), moved = agreed.filter((v) => v.moved !== 0 && !v.modelChanged), still = agreed.filter((v) => v.moved === 0 && !v.modelChanged);
  // Sources that hardly moved and agree now say that the level was always here: the others only came back to it.
  const steady = still.filter((v) => v.features.deviation_ppm !== undefined && 2 * Math.abs(v.features.deviation_ppm) < cal.providers[v.p].move_ppm);
  const revised = usable.filter((v) => !v.faults.length && v.modelChanged && (v.moved !== 0 || v.modelOnly || v.overlap));
  const groupsOf = (vs) => uniq(vs.map((v) => v.group).filter(Boolean));
  const upWith = groupsOf(moved.filter((v) => v.moved > 0)), downWith = groupsOf(moved.filter((v) => v.moved < 0)), movers = upWith.length >= downWith.length ? upWith : downWith;
  if (revised.length) {
    const evidence = [...revised.flatMap((v) => [cite(v.newest, "new_model"), ...v.modelEvidence]), ...still.concat(moved).map((v) => cite(v.newest, "unchanged_model"))];
    if (moved.length && !still.length) findings.push({ category: "unknown", cause: "model_and_level_changed", alternatives: ["legitimate_change", "model_revision"], evidence });
    else if (still.some((v) => v.group) || revised.every((v) => v.explained)) findings.push({ category: "model_revision", cause: "model_revision", certainty: still.some((v) => v.group) && revised.some((v) => v.explained) ? "high" : "limited", providers: revised.map((v) => v.p), evidence });
    else findings.push({ category: "unknown", cause: "model_change_not_separated", alternatives: ["legitimate_change", "model_revision"], evidence });
  } else if (moved.length) {
    const evidence = moved.flatMap((v) => [cite(v.newest, "moved"), cite(v.prior.at(-1), "earlier_level")]);
    if (movers.length >= 2 && groupsOf(steady).length >= movers.length) { /* a return to the usual level explains itself */ }
    else if (movers.length >= 2 && now.center !== null) findings.push({ category: "legitimate_change", cause: "independent_agreement", certainty: movers.length > 2 ? "high" : "limited", evidence, direction: movers === upWith ? "up" : "down" });
    else if (groupsOf(usable).length < 2) findings.push({ category: "insufficient_evidence", cause: usable.length > 1 ? "dependent_observations" : "single_source", alternatives: ["legitimate_change", "provider_incident"], evidence });
    else if (movers.length < 2 && moved.some((v) => at(v.eff).groups < 2)) findings.push({ category: "insufficient_evidence", cause: "other_sources_not_current", alternatives: ["legitimate_change", "provider_incident"], evidence });
  }
  // Several sources and no known spread between them: a wrong one could not be noticed.
  if (cal.divergence_ppm === null && groupsOf(usable).length > 1 && usable.some((v) => v.sufficient)) findings.push({ category: "insufficient_evidence", cause: "no_comparison_scale", alternatives: rivals(), evidence: usable.map((v) => cite(v.newest, "reading")) });
  if (now.center === null && now.split && before.split) findings.push({ category: "unknown", cause: "conflicting_sources", alternatives: ["legitimate_change", "provider_incident"], evidence: usable.map((v) => cite(v.newest, "conflicting_reading")) });

  // 5. Nothing usable, or no scale to judge a change by.
  if (!findings.length) {
    if (!usable.length && !views.some((v) => v.quiet)) findings.push({ category: "insufficient_evidence", cause: "no_usable_reading", alternatives: rivals(), evidence: newest(S, T, K) });
    else if (usable.length && !usable.some((v) => v.sufficient)) findings.push({ category: "insufficient_evidence", cause: "insufficient_history", alternatives: rivals(), evidence: usable.map((v) => cite(v.newest, "reading")) });
  }
  const rank = (f) => (f.category === "chain_incident" ? 0 : f.cause === "unconfirmed_reorganization" ? 1 : f.category === "shared_upstream_failure" ? 2 : f.from_faults ? 3 : f.category === "model_revision" || f.cause.startsWith("model_") || f.cause === "chain_state_conflict" ? 4 : f.category === "unknown" ? 5 : 6);
  findings.sort((a, b) => rank(a) - rank(b) || compare(a.cause, b.cause));
  const doubt = findings.some((f) => ABSTAINED.includes(f.category));
  const valid = now.center !== null && (current || !doubt) ? now.with.filter((v) => !v.faults.length).map((v) => [v, now.used.get(v)]) : usable.length && !now.split && !doubt ? usable.filter((v) => !v.faults.length).map((v) => [v, v.newest]) : [];
  const best = valid.reduce((a, x) => (a === null || x[1].eff > a[1].eff ? x : a), null);
  const valid_now = best && { value: best[1].value, unit: best[1].unit, effective_at: iso(best[1].eff), provider: best[0].p, id: best[1].id, digest: best[1].digest };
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

/** The newest block a provider had answered with by T. */
function heightOf(P, T) {
  for (let i = P ? lastSlot(P.slots, T) : -1, n = 0; i >= 0 && n < 4; i--, n++) { const c = contentAt(P.slots[i], T); if (c?.block) return c; }
  return null;
}
/** The value as compared: without the share by which this provider was always off. */
const level = (n, c) => (c.offset_ppm ? (n * 1_000_000n) / BigInt(1_000_000 + c.offset_ppm) : n);
/**
 * Who is independent of whom at time t. It starts from the calibration window. A provider or node that names
 * another upstream than it had is joined to everybody behind either one. So a claim never adds independence.
 */
function kinship(S, net, calibration, { K, gaps }) {
  const own = `${S.network}|`, base = Object.entries(calibration.upstreams).filter(([k, group]) => k.startsWith(own) && group !== null).map(([k, group]) => [k.slice(own.length), group]), at = new Map();
  const claimed = (who, t) => {
    const cut = who.indexOf(":"), name = who.slice(cut + 1);
    if (who.slice(0, cut) === "source") { const s = net?.sources[name], c = s?.claims.findLast((x) => x.known <= t); if (s && !c && s.lost.claims !== undefined) gaps.evicted = true; return c?.upstream ?? null; }
    const slots = S.providers[name]?.slots ?? []; for (let i = lastSlot(slots, t); i >= 0; i--) if (contentAt(slots[i], t)) return contentAt(slots[i], K).upstream;
    return null;
  };
  const build = (t) => {
    const parent = new Map(), find = (g) => { while (parent.has(g)) g = parent.get(g); return g; }, join = (x, y) => { const [a, b] = [find(x), find(y)].sort(compare); if (a !== b) parent.set(b, a); };
    const groups = new Map(base), all = new Set(groups.values()); for (const [who, group] of base) { const c = claimed(who, t); if (c) { all.add(c); join(group, c); } }
    const group = (who) => (groups.has(who) ? find(groups.get(who)) : null);
    return { group, /** Every upstream that can be behind this one, with one more that a report names. */ names: (who, also) => { const g = group(who), more = also ? find(also) : g; return g === null ? [] : uniq([...all, ...(also ? [also] : [])].filter((x) => [g, more].includes(find(x)))); } };
  };
  return (t) => at.get(t) ?? at.set(t, build(t)).get(t);
}

/** Heads, stalls, finality and reorganizations as known. Two reports count twice only with two upstreams. */
function readChain(net, cal, kin, heights, { T, K, hold, floor, missed, gaps }) {
  const lineage = (kind, name) => kin(T).group(`${kind}:${name}`), out = { head: null, advancing: [], stalled: null, finality: null, conflict: null, reorgs: [], finalized: [], gone: new Set() }, sources = Object.keys(net?.sources ?? {}).sort(compare);
  const lastBy = (s, name, t) => { const x = net.sources[s][name].findLast((y) => y.known <= t); if (!x && net.sources[s].lost[name] !== undefined) gaps.evicted = true; return x; };
  /** The greatest height that a second independent source is near to. One source alone is believed only when it is the only one. */
  out.headAt = (t) => {
    const heads = sources.flatMap((s) => { const h = lastBy(s, "head", t); return h ? [{ group: lineage("source", s), number: h.block.number, evidence: cite(h, "chain_head") }] : []; }).sort((a, b) => b.number - a.number), all = [...heads, ...heights];
    return heads.find((h) => { const others = all.filter((x) => x.group !== null && x.group !== h.group); return !others.length || others.some((x) => x.number >= h.number - floor); }) ?? null;
  };
  if (!net) return out;
  out.head = out.headAt(T);
  const stalled = [], late = [], judged = [];
  for (const s of sources) {
    const group = lineage("source", s), h = lastBy(s, "head", T), f = lastBy(s, "finalized", T), polled = (x) => x.seen.findLast((t) => t <= T) ?? -Infinity;
    for (const x of net.sources[s].finalized) if (x.known <= K) out.finalized.push({ hash: x.block.hash, evidence: cite(x, "finalized_mark") });
    if (!h || group === null || !cal || cal.stall_ms === null || T - polled(h) > cal.stall_ms) continue;
    const row = { group, number: h.top, evidence: cite(h, "chain_head") };
    if (T - h.rise > cal.stall_ms) stalled.push(row); else out.advancing.push(row);
    // Finality stalls when old marks are still reported. No report at all says nothing about it.
    // It stalls when the mark stays while the chain makes enough blocks for the missing updates, or when it falls ever further behind.
    const F = cal.finality; if (!f || !F || T - polled(f) > cal.stall_ms) continue;
    // Judged at the last moment that the mark was reported. What the head did after that says nothing about a mark that nobody asked for.
    const asked = polled(f), topAt = (t) => net.sources[s].head.findLast((y) => y.known <= t)?.top, top = topAt(asked) ?? h.top, then = topAt(f.rise) ?? (net.sources[s].lost.head === undefined ? h.top : -1), stays = asked - f.rise > F.wait_ms && top - then >= missed * F.step_blocks;
    judged.push(group); if (stays || top - f.top > F.lag) late.push({ group, evidence: [cite(h, "chain_head"), cite(f, "finalized_mark")] });
  }
  const groups = (xs) => uniq(xs.map((x) => x.group));
  if (groups(stalled).length >= 2 && !out.advancing.length) {
    const top = Math.max(...stalled.map((x) => x.number)), beyond = heights.filter((x) => x.number > top + floor);
    if (beyond.length) out.conflict = [...stalled, ...beyond].map((x) => x.evidence); else out.stalled = { groups: groups(stalled), evidence: stalled.map((x) => x.evidence) };
  }
  // One lineage alone may be the reason itself. When another one reports ordinary finality there is nothing to say, and when there is no other one, that is what is missing.
  const alone = groups(late).length === 1 && uniq(judged).length === 1;
  if (groups(late).length >= 2 || alone) out.finality = { groups: groups(late), alone, sure: cal.finality.sure, evidence: late.flatMap((x) => x.evidence) };
  // Confirmed per removed block, never per event: two reports that name different
  // blocks do not confirm each other. A confirmed orphan stays unusable for good.
  const by = new Map();
  for (const r of net.reorgs) {
    if (r.known > K || r.eff > T) continue;
    if (T - r.eff <= hold) out.reorgs.push(r);
    for (const h of r.orphaned) { const x = by.get(h) ?? by.set(h, { linked: false, reports: [] }).get(h), names = kin(r.known).names(`source:${r.source}`, r.upstream); x.linked ||= r.basis === "linked"; if (names.length) x.reports.push(names); }
  }
  for (const [h, x] of by) if (x.linked || x.reports.some((a, i) => x.reports.slice(i + 1).some((b) => !a.some((name) => b.includes(name))))) out.gone.add(h);
  return out;
}

function readProvider(p, P, cal, net, chain, { T, K, hold, config, gaps, group }) {
  const c = cal.providers[p], least = BigInt(cal.least_base), v = { p, group, faults: [], format: [], orphaned: [], usable: false, sufficient: c.sufficient, moved: 0, modelChanged: false, overlap: false, explained: false, readings: [], modelEvidence: [], prior: [], frozen: false, features: {} };
  const fault = (cause, evidence) => v.faults.push({ cause, evidence });
  const slots = [], valuedNow = (x) => x.n !== null && x.unit === cal.unit && (!c.schemas.length || c.schemas.includes(x.schema)) && !(x.block && chain.gone.has(x.block.hash)), overlaps = [];
  if (P) { // Newest first. Times without a usable value do not use up the window, so the earlier level survives a quiet spell or a fault.
    let i = lastSlot(P.slots, T), values = 0;
    for (let n = 0; i >= 0 && n < LIMITS.scan && values <= config.window; i--, n++) { const s = P.slots[i], first = contentAt(s, T); if (first) { const x = { s, first, c: contentAt(s, K) }; slots.push(x); if (valuedNow(x.c)) values++; } }
    if (i < 0 && values <= config.window && P.lost.slots !== undefined) gaps.evicted = true;
    if (["repeats", "suspects", "conflicts", "outside"].some((k) => P.lost[k] !== undefined && P.lost[k] >= T - hold)) gaps.evicted = true;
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
  if (b && c.block_skew_ms !== null && Math.abs(top.s.eff - b.time) > c.block_skew_ms) v.faults.push({ cause: "timestamp_error", by_block: true, evidence: [cite(top.c, "time_disagrees_with_block")] });
  if (c.schemas.length && !c.schemas.includes(top.c.schema)) v.format.push({ cause: "schema_change", evidence: [cite(top.c, "unknown_schema"), ...slots.filter((x) => c.schemas.includes(x.c.schema)).slice(0, 1).map((x) => cite(x.c, "known_schema"))] });
  if (top.c.unit !== cal.unit) fault("unit_change", [cite(top.c, "other_unit")]);
  if (top.c.protocol === null) fault("missing_metadata", [cite(top.c, "protocol_missing")]);
  else if (top.c.protocol !== cal.protocol) fault("identity_conflict", [cite(top.c, "other_protocol")]);
  if (top.c.n !== null && top.c.model === null && c.models.length) fault("missing_metadata", [cite(top.c, "model_missing")]);
  const silent = v.faults.some((f) => f.cause.startsWith("outage"));
  // How far behind it was when it last answered, not how far behind the answer is by now.
  const seen = chain.headAt(arrived), lag = b && seen ? Math.max(0, seen.number - b.number) : null, source = top.first.collected - top.s.eff, index = top.first.known - top.first.collected;
  if (!silent) {
    if (lag !== null && c.block_lag !== null && lag > c.block_lag && index <= (c.index_delay_ms ?? Infinity)) fault("block_lag", [cite(top.c, "behind_head"), seen.evidence]);
    if (c.source_delay_ms !== null && source > c.source_delay_ms && lag !== 0 && !v.faults.some((f) => f.cause === "timestamp_error")) fault("source_delay", [cite(top.first, "old_when_read")]);
    if (c.index_delay_ms !== null && index > c.index_delay_ms) fault("delayed_indexing", [cite(top.first, "late_after_collection")]);
  }
  for (const x of P.conflicts.filter(recent).slice(-2)) fault("conflicting_revision", [{ ...x.a, role: "first_answer" }, { ...x.b, role: "second_answer" }]);
  if (top.c.complete_ppm !== null && c.complete_ppm !== null && top.c.complete_ppm < c.complete_ppm) fault("incomplete", [cite(top.c, "partial_reading")]);
  // Coarser rounding matters only when one rounding step could look like a disagreement.
  if (c.decimals !== null && top.c.n !== null && top.c.decimals < c.decimals && 2 * Math.abs(ppm(top.c.n + 10n ** BigInt(18 - top.c.decimals), top.c.n, least)) > (cal.divergence_ppm ?? 0)) fault("precision_change", [cite(top.c, "other_precision")]);
  // Asked again while the chain had no newer block, a provider can only repeat itself. That is not a duplicate.
  const repeats = P.repeats.filter((x) => recent(x) && !(x.height !== null && x.known - x.first >= config.tick_ms && chain.headAt(x.known)?.number <= x.height));
  if (repeats.length >= config.repeat_limit + c.repeats) fault("duplicate_delivery", repeats.slice(-4).map((x) => cite(x, "repeat")));

  // Corrections known by T, and what they changed.
  for (const { s } of slots) {
    const revs = s.revs.filter((x) => x.known <= T).sort((x, y) => x.rev - y.rev);
    for (let i = 1; i < revs.length; i++) {
      const [old, neu] = [revs[i - 1], revs[i]];
      if (old.n === null || neu.n === null || (old.block && chain.gone.has(old.block.hash)) || neu.known <= old.known || neu.known < T - hold) continue; // an older revision that arrives late corrects nothing
      const size = Math.abs(ppm(neu.n, old.n, least)), pair = [cite(old, "first_value"), cite(neu, "corrected_value")];
      if (c.move_ppm === null || size <= c.move_ppm) continue;
      if (old.model !== neu.model) { v.overlap = true; overlaps.push(ppm(neu.n, old.n, least)); v.modelEvidence.push(cite(old, "same_time_old_model"), cite(neu, "same_time_new_model")); } else fault("historical_correction", pair);
    }
    for (const r of s.revs) if (r.known <= K && r.block && chain.reorgs.some((x) => x.orphaned.includes(r.block.hash))) v.orphaned.push(r);
  }
  const old = P.outside.filter(recent);
  if (old.length) fault("historical_correction", old.slice(-4).map((x) => cite(x, "correction_older_than_history")));

  const valued = slots.filter((x) => valuedNow(x.c));
  for (const x of valued) x.c = { ...x.c, n: x.c.n, eff: x.s.eff };
  v.readings = valued.map((x) => x.c);
  const lead = valued[0], models = valued.map((x) => x.c.model), change = models.findIndex((m) => m !== models[0]);
  if (lead) {
    const named = lead.c.model !== null; // a missing label is missing metadata, not a new model
    v.newest = lead.c; v.eff = lead.s.eff; v.prior = valued.slice(1).map((x) => x.c).reverse(); v.usable = true;
    v.modelChanged = named && (change > 0 || slots.some((x) => x.s.revs.some((r) => r.known <= K && r.model !== null && r.model !== models[0])));
    v.modelChanged ||= named && c.models.length > 0 && !c.models.includes(lead.c.model); // no calibration for this model yet
    if (change > 0) v.modelEvidence.unshift(cite(valued[change].c, "last_old_model"));
    if (v.prior.length >= config.window && c.move_ppm !== null) { const d = ppm(lead.c.n, center(v.prior.map((x) => x.n), config.estimator), least); v.features.deviation_ppm = d; v.moved = Math.abs(d) > c.move_ppm ? Math.sign(d) : 0; }
    else v.sufficient = false;
    // The step from the old model's readings to the new one's has to be the step that both models show for one time.
    const step = change > 0 ? ppm(center(v.readings.slice(0, change).map((x) => x.n), "mad"), center(v.readings.slice(change).map((x) => x.n), "mad"), least) : 0;
    v.explained = v.overlap && (change > 0 ? overlaps.some((o) => Math.abs(step - o) <= c.move_ppm) : v.moved === 0);
    v.frozen = valued.length >= config.frozen && valued.slice(0, config.frozen).every((x) => x.c.n === lead.c.n);
  }
  if (top.first.status === "no_activity") v.quiet = true;
  if (v.format.length) { v.usable = false; v.newest = top.c; v.eff = top.s.eff; v.raw = top.c.unit === cal.unit ? top.c.n : null; }
  Object.assign(v.features, { age_ms: T - top.s.eff, since_delivery_ms: T - arrived, block_lag: lag, source_delay_ms: source, index_delay_ms: index, complete_ppm: top.c.complete_ppm, revision: top.c.rev, schema: top.c.schema, repeats: repeats.length, readings: valued.length, limit_ppm: c.move_ppm });
  return v;
}

/**
 * The largest agreeing set of independent groups around time t. It needs two
 * groups and more than half of those that read near t. Only providers with
 * enough calibration count as a group. A provider with a new model measures
 * something else, so it has no vote where two others can decide.
 */
function agreement(vs, t, half, cal) {
  const rows = [], used = new Map();
  for (const v of vs) { const x = v.readings.reduce((a, y) => (Math.abs(y.eff - t) <= half && (a === null || Math.abs(y.eff - t) < Math.abs(a.eff - t)) ? y : a), null); if (x) { rows.push({ v, n: level(x.n, cal.providers[v.p]) }); used.set(v, x); } }
  const count = (rs) => new Set(rs.filter((r) => cal.providers[r.v.p].sufficient).map((r) => r.v.group).filter(Boolean)).size, voters = rows.filter((r) => !r.v.modelChanged), voting = count(voters) >= 2 ? new Set(voters) : new Set(rows);
  const groupsIn = (rs) => count(rs.filter((r) => voting.has(r))), groups = groupsIn(rows), tol = cal.divergence_ppm, none = { center: null, with: [], apart: [], split: false, used, groups };
  if (tol === null || !rows.length) return none;
  const near = (a, b) => Math.abs(ppm(a, b, BigInt(cal.least_base))) <= tol;
  let best = none, size = 0, rival = false;
  for (const c of [...rows].sort((a, b) => (a.n < b.n ? -1 : a.n > b.n ? 1 : compare(a.v.p, b.v.p)))) {
    const inside = rows.filter((r) => near(r.n, c.n)), n = groupsIn(inside);
    if (n > size) { size = n; rival = false; best = { ...none, center: c.n, with: inside.map((r) => r.v), apart: rows.filter((r) => !near(r.n, c.n)).map((r) => r.v) }; }
    else if (n === size && best.center !== null && !near(c.n, best.center)) rival = true;
  }
  const split = rows.some((a) => rows.some((b) => a.v.group !== b.v.group && !near(a.n, b.n)));
  return size >= 2 && size * 2 > groups && !rival ? best : { ...none, split };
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
    // A shared failure needs an independent source without it. A moving chain is one only for silence and delay.
    const whole = g !== null && members.length > 1 && mine.length === members.length && causes.length === 1, contrasted = wellGroups.length > 0 || (NEEDS_CONTRAST.has(causes[0]) && moving.length > 0);
    if (whole && !contrasted) { found.push({ from_faults: true, category: "insufficient_evidence", cause: "no_independent_contrast", providers: mine.map((v) => v.p), alternatives: ["provider_incident", "shared_upstream_failure"], evidence: evidence(mine) }); continue; }
    if (whole) found.push({ from_faults: true, category: "shared_upstream_failure", cause: causes[0], providers: mine.map((v) => v.p), certainty, evidence: [...evidence(mine), ...extra] });
    else for (const v of mine) found.push({ from_faults: true, category: "provider_incident", cause: causeOf(v), providers: [v.p], certainty, evidence: [...evidence([v]), ...extra] });
  }
  return found;
}
