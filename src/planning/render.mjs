// Markdown for people. All text from GitHub or documents is quoted and made inert, so that it cannot mention, link or close anything.
import { SECTIONS } from "./spec.mjs";
import { safe } from "./text.mjs";

const title = (s) => { const t = s.replaceAll("_", " "); return t[0].toUpperCase() + t.slice(1); };
const where = (r) => (r.kind === "github" ? `${r.type} ${r.number}, ${r.field}${r.end ? ` characters ${r.start} to ${r.end}` : ""}` : `${safe(r.path)}:${r.start_line}-${r.end_line} at ${r.commit.slice(0, 12)}`);
const subject = (s) => (s.type === "file" ? safe(s.path) : `${s.type} ${s.number}`);

export function renderSpec({ spec, digest }) {
  const refs = [], tag = (r) => { const k = JSON.stringify(r); let i = refs.findIndex((x) => x.k === k); if (i < 0) i = refs.push({ k, r }) - 1; return `[S${i + 1}]`; };
  const line = (x) => (x.basis === "unknown" ? `- **Unknown.** ${plain(x.text)}` : x.basis === "rule" ? `- ${plain(x.text)} _(rule)_` : `- ${x.quoted ? `"${safe(x.text)}"` : plain(x.text)} ${x.sources.map(tag).join(" ")}`);
  const body = SECTIONS.flatMap((s) => [`## ${title(s)}`, "", ...spec.sections[s].map(line), ""]);
  return [
    `# ${safe(spec.title)}`, "", `Proposal only. Nothing was published, assigned or approved. Status: ${title(spec.status)}.`, "",
    `Workflow: ${spec.workflow}. Risk: ${spec.risk}. Unknowns: ${spec.unknowns}.${spec.repository ? ` Revision: ${spec.repository.repo} at ${spec.repository.commit}.` : ""}${spec.writable ? "" : " This repository is read-only for DSI, so its owners must do the work."}`, "",
    ...(spec.blockers.length ? ["## Resolve first", "", ...spec.blockers.map((b) => `- ${title(b.kind)} (${b.status}): ${b.reason.replaceAll("_", " ")}`), ""] : []),
    ...body, "## Sources", "", ...(refs.length ? refs.map((x, i) => `- S${i + 1}: ${where(x.r)}`) : ["None."]), "", `Digest: ${digest}`, "",
  ].join("\n");
}
/* Our own sentences use code marks around names. Those names can come from a repository, so everything else is still made safe. */
const plain = (s) => {
  const parts = s.replace(/\s+/g, " ").split("`");
  if (parts.length % 2 === 0) return safe(s);   // a mark without its partner would shift all others
  return parts.map((p, i) => (i % 2 ? `\`${p}\`` : `${/^\s/.test(p) && i ? " " : ""}${safe(p)}${/\S\s$/.test(p) && i < parts.length - 1 ? " " : ""}`)).join("");
};

export function renderReport({ report, digest }) {
  const out = [`# Backlog report for ${safe(report.repo)}`, "", `${report.findings.length} findings. A person decides on each one. Nothing was closed, assigned or changed.`, ""];
  if (report.gaps.length) out.push(`Missing evidence: ${report.gaps.map((g) => g.replaceAll("_", " ")).join(", ")}.`, "");
  out.push("| Finding | Verified | Probable | Unknown |", "|---|---|---|---|", ...Object.entries(report.counts).map(([k, c]) => `| ${title(k)} | ${c.verified} | ${c.probable} | ${c.unknown} |`), "");
  for (const [kind, list] of Map.groupBy(report.findings, (f) => f.kind)) out.push(`## ${title(kind)}`, "", ...list.map((f) => `- **${title(f.status)}**: ${f.subjects.map(subject).join(", ")}. ${title(f.reason)}.${f.evidence.length ? ` Source: ${f.evidence.slice(0, 3).map(where).join("; ")}.` : ""}`), "");
  out.push(`Digest: ${digest}`, "");
  return out.join("\n");
}
export function renderPlan({ plan, digest }) {
  const h = plan.hours, by = new Map(plan.items.map((x) => [x.id, x]));
  return [
    "# Work plan", "", `Longest path: ${h.path_low} to ${h.path_high} hours, most likely ${h.path_likely}. With ${plan.max_writers} writers: about ${h.with_writer_limit_likely} hours. The estimates are not validated${h.without_estimate ? `, and ${h.without_estimate} items have none` : ""}.`, "",
    `Critical path: ${plan.critical_path.join(", ") || "none"}.`, "", "## Order", "", ...plan.groups.map((g) => `- From hour ${g.start}: ${g.items.map((id) => `${id} (${safe(by.get(id).title)})`).join("; ")}`), "",
    "## Held", "", ...(plan.items.filter((x) => x.slack_likely === null).map((x) => `- ${x.id}: ${x.readiness.replaceAll("_", " ")}${x.waits_for.length ? ` (${x.waits_for.join(", ")})` : ""}`)), "",
    "## File conflicts", "", ...plan.conflicts.map((c) => `- ${c.a} and ${c.b}: ${c.paths.map(safe).join(", ")}`), "", `Digest: ${digest}`, "",
  ].join("\n");
}
export const renderChanges = ({ changes, digest }) => [`# Proposed backlog changes for ${safe(changes.repo)}`, "", "Not published and not approved. No issue is closed or assigned.", "",
  ...changes.changes.flatMap((c) => [`## Issue ${c.issue}`, "", ...c.rationale.map((r) => `- ${title(r.kind)} (${r.status}), ${r.reason.replaceAll("_", " ")}: ${r.subjects.map(subject).join(", ")}. ${r.evidence.length ? `Source: ${r.evidence.slice(0, 2).map(where).join("; ")}` : "Source: unknown"}`), ...c.question.map((q) => `- Question: ${q}`), "", ...fence(c.diff), "", ...(c.append.length ? ["The issue text was changed when it was read, so only an addition is proposed:", "", ...fence(c.append.join("\n"), ""), ""] : [])]),
  ...(changes.milestones.length ? ["## Milestones", "", ...changes.milestones.map((m) => `- ${m.proposal}`), ""] : []), `Digest: ${digest}`, ""].join("\n");
/** A fence longer than any run of backticks inside it. */
const fence = (s, kind = "diff") => { const n = "`".repeat(Math.max(3, ...[...s.matchAll(/`+/g)].map((m) => m[0].length + 1))); return [`${n}${kind}`, s.replace(/\n$/, ""), n]; };
