// Versioned assurance records. Four kinds, all append-only:
//
//   deployment  one contract on one chain and how its code is resolved
//   change      something proposed, scheduled, executed, cancelled, paused or
//               unpaused. Only `executed` alters what is in force
//   claim       dated evidence about a stated scope (audit, formal proof, ...)
//   incident    a published event with its own status
//
// Each record has a stable id and revisions. A revision has two times:
// effective_at (when it happened) and known_at (when a reader could know).
// Corrections add a revision, so an earlier as-of answer never changes.
import { digest, deepFreeze, canonical, compare } from "../replay/lib/canonical.mjs";
import { instant } from "../replay/lib/evidence.mjs";

export class RecordError extends TypeError { constructor(code, where) { super(code); this.code = code; this.where = where ?? null; } }
const E = {
  proxy: ["none", "direct", "beacon", "unknown"],
  stage: ["proposed", "queued", "executed", "cancelled", "paused", "unpaused"],
  surface: ["implementation", "admin", "access_control", "oracle", "bridge", "governance", "liquidity", "parameter"],
  claim_type: ["audit", "formal_verification", "internal_review"],
  report: ["published", "withdrawn"],
  finding: ["open", "acknowledged", "fixed_unreviewed", "fixed_reviewed", "disputed"],
  confidence: ["confirmed", "disputed", "retracted"],
};
export const ENUMS = deepFreeze(E);
const HEX = /^[0-9a-f]{64}$/;
const SETTINGS = ["version", "optimizer_runs", "evm_version", "settings_digest"];

const COMMON = ["kind", "id", "revision", "effective_at", "known_at", "evidence", "citations"];
/** Every field a record can have. An unknown one is refused, because a field that is stored and never read looks like a check that was made. */
const FIELDS = {
  deployment: ["proxy", "beacon_id", "code_hash", "depends_on", "component", "source_revision", "compiler"],
  change: ["subject_id", "surface", "stage", "confidence", "proposal_id", "new_code_hash", "new_source_revision", "new_compiler"],
  claim: ["claim_type", "report_status", "deployment_id", "valid_until", "findings", "assumes", "scope"],
  incident: ["confidence", "subject_ids"],
};
const SCOPE = ["source_revision", "code_hash", "compiler", "components"];

function check(r) {
  const at = r?.id ?? "?", bad = (c) => { throw new RecordError(c, at); }, one = (list, v, c) => { if (!list.includes(v)) bad(c); };
  if (typeof r?.id !== "string" || !r.id) bad("bad_id");
  if (!Number.isSafeInteger(r.revision) || r.revision < 1) bad("bad_revision");
  try { instant(r.known_at); instant(r.effective_at); } catch { bad("bad_time"); }
  if (!Array.isArray(r.evidence) || !r.evidence.length || !r.evidence.every((e) => typeof e === "string" && e)) bad("evidence_required");
  const only = (o, names) => { for (const k of Object.keys(o)) if (!names.includes(k)) bad("unknown_field"); };
  if (!Object.hasOwn(FIELDS, r.kind)) bad("bad_kind"); only(r, [...COMMON, ...FIELDS[r.kind]]);
  const settings = (c) => { if (c === null || c === undefined) return; if (typeof c !== "object" || SETTINGS.some((k) => c[k] === undefined || c[k] === "")) bad("compiler_settings_incomplete"); only(c, SETTINGS); }, name = (v, c) => { if (!(v === null || v === undefined || (typeof v === "string" && v))) bad(c); };
  if (r.kind === "deployment") {
    name(r.component, "bad_component"); name(r.source_revision, "bad_source_revision"); settings(r.compiler);
    one(E.proxy, r.proxy, "bad_proxy");
    if ((r.proxy === "beacon") !== (typeof r.beacon_id === "string")) bad("bad_beacon");
    if (r.code_hash !== null && !HEX.test(r.code_hash)) bad("bad_code_hash");
    if (!Array.isArray(r.depends_on)) bad("depends_on_required");
  } else if (r.kind === "change") {
    one(E.stage, r.stage, "bad_stage"); one(E.surface, r.surface, "bad_surface"); one(E.confidence, r.confidence, "bad_confidence");
    if (typeof r.subject_id !== "string") bad("bad_subject");
    if (instant(r.effective_at) > instant(r.known_at) && r.stage !== "proposed" && r.stage !== "queued") bad("known_before_it_happened");
    name(r.new_source_revision, "bad_source_revision"); settings(r.new_compiler);
    if (r.stage === "executed" && r.surface === "implementation" && r.new_code_hash !== null && !HEX.test(r.new_code_hash)) bad("bad_code_hash");
  } else if (r.kind === "claim") {
    one(E.claim_type, r.claim_type, "bad_claim_type"); one(E.report, r.report_status, "bad_report_status");
    if (typeof r.deployment_id !== "string") bad("bad_deployment");
    const s = r.scope; if (!s || typeof s !== "object") bad("scope_required");
    for (const k of SCOPE) if (!(k in s)) bad(`scope_missing_${k}`);
    only(s, SCOPE); settings(s.compiler);
    if (s.code_hash !== null && !HEX.test(s.code_hash)) bad("bad_code_hash");
    if (s.source_revision === "" || !(s.source_revision === null || typeof s.source_revision === "string")) bad("bad_source_revision");
    if (!Array.isArray(s.components) || !s.components.length || s.components.some((c) => typeof c !== "string" || !c)) bad("components_required");
    for (const f of r.findings ?? bad("findings_required")) one(E.finding, f.status, "bad_finding");
    if (!Array.isArray(r.assumes)) bad("assumes_required");
    for (const a of r.assumes) { one(E.surface, a.surface, "bad_surface"); if (typeof a.subject_id !== "string") bad("bad_subject"); }
    if (r.valid_until !== null) try { instant(r.valid_until); } catch { bad("bad_time"); }
  } else if (r.kind === "incident") {
    one(E.confidence, r.confidence, "bad_confidence"); if (!Array.isArray(r.subject_ids) || !r.subject_ids.length) bad("bad_subject");
  }
}

export function createRegister() {
  const rows = [], byId = new Map(), views = new Map(); // one view for each moment asked about, until the next record
  return {
    /** Append one revision. The same revision again is a no-op; different content under it is refused. */
    add(record) {
      check(record);
      const same = byId.get(record.id) ?? [], dup = same.find((r) => r.revision === record.revision);
      if (dup) { if (canonical(dup) !== canonical(record)) throw new RecordError("revision_conflict", record.id); return digest(record); }
      if (same.some((r) => r.kind !== record.kind)) throw new RecordError("kind_changed", record.id);
      for (const r of same) if ((r.revision < record.revision) !== (instant(r.known_at) <= instant(record.known_at))) throw new RecordError("revision_order_conflicts_with_known_at", record.id);
      // A deployment revision corrects the record. Something that happened later is a change record.
      if (record.kind === "deployment" && same.some((r) => instant(r.effective_at) < instant(record.effective_at))) throw new RecordError("record_a_change_instead", record.id);
      const id = digest(record); // before storing, so that a value it refuses is never kept
      const row = deepFreeze(structuredClone(record)); rows.push(row); views.clear();
      if (byId.has(row.id)) byId.get(row.id).push(row); else byId.set(row.id, [row]);
      return id;
    },
    /** Latest revision of each record that was known at `knownAt`. */
    asKnown(knownAt) {
      const cut = instant(knownAt), best = new Map(); if (views.has(cut)) return views.get(cut); if (views.size > 15) views.clear();
      for (const r of rows) if (instant(r.known_at) <= cut && (!best.has(r.id) || best.get(r.id).revision < r.revision)) best.set(r.id, r);
      const view = Object.freeze([...best.values()].sort((a, b) => compare(a.id, b.id))); views.set(cut, view); return view;
    },
    /** One record as it was known at `knownAt`, without building the whole view. */
    recordAsKnown(id, knownAt) { const cut = instant(knownAt); return (byId.get(id) ?? []).reduce((best, r) => (instant(r.known_at) <= cut && (!best || best.revision < r.revision) ? r : best), undefined); },
    knownTimes: () => [...new Set(rows.map((r) => r.known_at))].sort((a, b) => instant(a) - instant(b)),
    history: (id) => [...(byId.get(id) ?? [])].sort((a, b) => a.revision - b.revision),
  };
}
