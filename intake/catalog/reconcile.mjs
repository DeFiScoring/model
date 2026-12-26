// Tab reconciliation: every baseline tab and every observed tab gets exactly
// one line with a disposition and its reasons. Nothing is dropped silently.
import { fail, isObj, present, isUtc, sameIdentity } from "../../src/intake/kit.mjs";

export const DISPOSITIONS = Object.freeze(["import", "hold", "out-of-scope"]);
const REVIEW = new Set(["unreviewed_tab", "new_tab", "renamed_tab", "missing_tab", "duplicate_title", "conflicting_tab_id", "header_changed", "formulas_changed", "missing_required_header", "duplicate_header", "hidden_tab"]);
const norm = (s) => s.normalize("NFC").trim();

/** Without the exporter, nobody can tell that the reviewer is a second person. */
const exporter = (o) => typeof o.exported_by === "string" && o.exported_by.trim() !== "";

/** Private reviewed dispositions for tabs whose names are not public. The reviewer must not be the exporter. */
export function applyOverlay(policy, overlay) {
  if (!overlay) return policy;
  if (overlay.schema !== "dsi.tab-overlay.v1" || !isObj(overlay.tabs) || !exporter(overlay)) fail("overlay_malformed", "schema, tabs and exported_by");
  const tabs = { ...policy.tabs };
  for (const [title, d] of Object.entries(overlay.tabs)) {
    if (!DISPOSITIONS.includes(d.disposition) || typeof d.reason !== "string" || !d.reason || typeof d.reviewer !== "string" || !d.reviewer || !isUtc(d.reviewed_at)) fail("overlay_malformed", "each entry needs disposition, reason, reviewer and reviewed_at");
    if (sameIdentity(d.reviewer, overlay.exported_by)) fail("overlay_self_review");
    if (Object.hasOwn(policy.tabs, title)) fail("overlay_overrides_public_policy");
    if (d.disposition === "import" && !d.id_column) fail("overlay_malformed", "an imported tab needs an id column");
    tabs[title] = d;
  }
  return { ...policy, tabs };
}
/**
 * True when a reviewer accepted exactly this snapshot as the new baseline. Until then every comparison is made
 * with the last accepted one, so a change stays visible however often the command runs.
 */
export function acceptedBy(overlay, snapshot) {
  const a = overlay?.accepts;
  if (a === undefined || a === null) return false;
  if (!isObj(a) || typeof a.content_digest !== "string" || typeof a.reviewer !== "string" || !a.reviewer || !isUtc(a.reviewed_at) || !exporter(overlay)) fail("overlay_malformed", "accepts needs exported_by, content_digest, reviewer and reviewed_at");
  if (sameIdentity(a.reviewer, overlay.exported_by)) fail("overlay_self_review");
  return a.content_digest === snapshot.content_digest;
}

/** previous: the tabs of the last accepted snapshot, or null for the first one. */
export function reconcileTabs({ policy, observed, previous = null }) {
  // The published count is the baseline until a reviewer has accepted a snapshot.
  const baseline = previous ? previous.length : policy.baseline.tab_count;
  const count = (key) => { const m = new Map(); for (const t of observed) { const k = key(t); if (present(k)) m.set(k, (m.get(k) ?? 0) + 1); } return m; };
  const titles = count((t) => norm(t.title)), ids = count((t) => t.tab_id);
  const prev = previous ?? [];
  const matched = new Set();
  const match = (t) => {
    let i = !present(t.tab_id) ? -1 : prev.findIndex((p) => p.tab_id === t.tab_id);
    let how = "id";
    if (i < 0) { i = prev.findIndex((p, k) => !matched.has(k) && (!present(p.tab_id) || !present(t.tab_id)) && norm(p.title) === norm(t.title)); how = "title"; }
    return i < 0 || matched.has(i) ? null : { i, p: prev[i], how };
  };
  const pending = [];
  const lines = observed.map((t) => {
    const title = norm(t.title); const entry = Object.hasOwn(policy.tabs, title) ? policy.tabs[title] : null;
    const reasons = [];
    const m = match(t);
    if (m) matched.add(m.i);
    if (titles.get(title) > 1) reasons.push("duplicate_title");
    if (present(t.tab_id) && ids.get(t.tab_id) > 1) reasons.push("conflicting_tab_id");
    if (m && norm(m.p.title) !== title) reasons.push("renamed_tab");
    if (m && m.p.header_digest !== t.header_digest) reasons.push("header_changed");
    if (t.hidden && entry?.hidden_reviewed !== true) reasons.push("hidden_tab");
    if (m && entry?.disposition === "import" && m.p.header_types_digest !== t.header_types_digest && !reasons.includes("header_changed")) reasons.push("formulas_changed");
    // New values are the normal case. They are recorded and need no review of the tab.
    if (m && m.p.header_digest === t.header_digest && m.p.values_digest !== t.values_digest) reasons.push("values_changed");
    const names = t.header.map((h) => h.name);
    if (entry?.disposition === "import") {
      const need = policy.required_headers[title] ?? [entry.id_column];
      if (need.some((h) => !names.includes(h))) reasons.push("missing_required_header");
      if (new Set(names.filter(Boolean)).size !== names.filter(Boolean).length) reasons.push("duplicate_header");
    }
    const line = { index: t.index, tab_id: t.tab_id, title, previous_title: m && norm(m.p.title) !== title ? norm(m.p.title) : null, proposed: entry?.disposition ?? policy.default.disposition, policy_reason: entry?.reason ?? policy.default.reason, reasons };
    if (!entry) reasons.push(policy.default.reason);
    if (previous && !m) pending.push([line, t]);
    return line;
  });
  // A vanished title with the same header as an unmatched tab may be a rename: say so, never assume it.
  for (const [line, t] of pending) {
    const i = prev.findIndex((p, k) => !matched.has(k) && p.header_digest === t.header_digest && t.header.length > 0);
    if (i >= 0) { matched.add(i); line.previous_title = norm(prev[i].title); line.reasons.push("renamed_tab"); } else line.reasons.push("new_tab");
  }
  const missing = prev.filter((_, i) => !matched.has(i)).map((p) => ({ index: null, tab_id: p.tab_id, title: norm(p.title), previous_title: null, proposed: "hold", policy_reason: "missing_tab", reasons: ["missing_tab"] }));
  const absent = previous ? [] : Object.keys(policy.tabs).filter((n) => !titles.has(n)).map((title) => ({ index: null, tab_id: null, title, previous_title: null, proposed: "hold", policy_reason: "missing_tab", reasons: ["missing_tab"] }));
  const all = [...lines, ...missing, ...absent].map((l) => {
    const review_required = l.reasons.some((r) => REVIEW.has(r));
    return { ...l, disposition: review_required ? "hold" : l.proposed, review_required };
  });
  const totals = { observed: observed.length, baseline, lines: all.length, missing: missing.length + absent.length, review_required: all.filter((l) => l.review_required).length };
  for (const d of DISPOSITIONS) totals[d] = all.filter((l) => l.disposition === d).length;
  return {
    schema: "dsi.tab-reconciliation.v1", policy_version: policy.version, lines: all, totals,
    baseline_reconciles: observed.length === baseline && totals.missing === 0,
    no_silent_omissions: lines.length === observed.length && matched.size + missing.length === prev.length,
  };
}

/** Counts and reason codes only. A title appears only when the public policy already names it. */
export function redactedSummary(rec, publicPolicy, snapshot) {
  const reasons = {};
  for (const l of rec.lines) for (const r of l.reasons) reasons[r] = (reasons[r] ?? 0) + 1;
  return {
    schema: "dsi.tab-reconciliation-summary.v1", totals: rec.totals, baseline_reconciles: rec.baseline_reconciles, no_silent_omissions: rec.no_silent_omissions, reasons,
    public_tabs: rec.lines.filter((l) => Object.hasOwn(publicPolicy.tabs, l.title)).map((l) => ({ title: l.title, disposition: l.disposition, reasons: l.reasons })),
    ...(snapshot ? { data_rows: snapshot.tabs.reduce((n, t) => n + t.data_rows, 0), formula_cells: snapshot.tabs.reduce((n, t) => n + t.formula_count, 0) } : {}),
  };
}
