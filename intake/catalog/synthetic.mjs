// A synthetic 95-tab register. Contains no value from the real one.
const cells = (r, values) => ({ r, cells: values.map((v, i) => (typeof v === "object" && v ? { c: i + 1, v: v.v, f: v.f, t: "number" } : { c: i + 1, v: String(v), f: null, t: typeof v === "number" ? "number" : "text" })).filter((c) => c.v !== "") });
export const CONTRACT_HEADERS = Object.freeze({
  "Evidence Log": ["Entry ID", "Agent ID", "UTC date", "Claim / field", "Official URL", "Quote / locator", "Revision", "Result", "Rights / restrictions", "Next action"],
  "Test Inventory": ["Test ID", "Source path", "Commit", "Suite", "Module", "Assertion", "Expected", "Verification", "Next action"],
  "Regression Library": ["Fixture ID", "Source", "Inputs", "Expected", "Oracle", "Failing commit", "Fixing commit", "Status"],
  "Verification Oracles": ["Oracle ID", "Algorithm", "Source revision", "Arithmetic profile", "Independent implementation", "Status"],
  "Research Gaps": ["Gap ID", "Capability", "Level", "Missing evidence", "Priority", "Owner role", "Status", "Next action"],
  "Agent Evaluations": ["Evaluation ID", "Model revision", "Task", "Configuration", "Result", "Evidence", "Status"],
});
const STATES = ["Proposed", "Verified", "Rejected", "Superseded"];
export function syntheticRegister({ tabs = 95, rowsPerTab = 4 } = {}) {
  const out = [];
  for (const [title, header] of Object.entries(CONTRACT_HEADERS)) {
    const state = title === "Evidence Log" ? "Result" : title === "Test Inventory" ? "Verification" : "Status";
    out.push({ title, rows: [header, ...Array.from({ length: rowsPerTab }, (_, i) => header.map((h, c) => (c === 0 ? `SYN-${title.split(" ").map((w) => w[0]).join("")}-${i + 1}` : h === state ? STATES[i % 4] : h === "UTC date" ? "2026-01-02" : `synthetic ${h} ${i + 1}`)))] });
  }
  out.push({ title: "Coverage Intelligence", rows: [["Run reference", "Commit", "File"]] });
  for (let i = out.length + 1; i <= tabs; i++) out.push({ title: `Synthetic Tab ${String(i).padStart(2, "0")}`, rows: [["Ref", `Field ${i}`, "Total"], [`SYN-${i}-1`, `value ${i}`, { v: "3", f: "1+2" }]] });
  return out.map((t, index) => ({ tab_id: `g${1000 + index}`, title: t.title, index, hidden: false, rows: t.rows.map((r, i) => cells(i + 1, r)) }));
}
/** Workbook port over synthetic tabs. Options inject the faults DSI-04 names. */
export function syntheticPort(tabs, { revision = "rev_1", pageSize = 40, dropPage = false, editDuringRead = false, truncateTab = null } = {}) {
  let reads = 0; let rev = revision;
  return {
    revision: async () => rev, modifiedAt: async () => "2026-01-03T00:00:00Z", tabCount: async () => tabs.length,
    listTabs: async (t) => { const s = Number(t ?? 0), e = s + pageSize; const page = tabs.slice(s, e).map(({ rows: _rows, ...x }) => x); return { tabs: page, next: e < tabs.length && !(dropPage && s > 0) ? String(e) : null }; },
    readTab: async (id) => { if (editDuringRead && ++reads === 10) rev = "rev_2"; return { rows: tabs.find((x) => (x.tab_id ?? x.title) === id).rows, complete: id !== truncateTab }; },
  };
}
