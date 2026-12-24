// Compares detection schedules on the same recorded path: shared repricing (a
// reading when a common price changes) against a fixed schedule. Every arm
// uses the same rule and reads the same path, so only the reading times differ.
import { seal, utcMs } from "../kernel/canonical.mjs";
import { timeline } from "./timeline.mjs";

const at = (path, t) => { let v = null; for (const p of path) { if (utcMs(p.at) > t) break; v = p; } return v; };
const spans = (events, end) => { const out = []; for (const e of events) { if (e.type === "breached") out.push({ from: utcMs(e.at), to: end, closed: false }); else if (e.type === "cleared" && out.length) Object.assign(out.at(-1), { to: utcMs(e.at), closed: true }); } return out; };

/**
 * path: the full recorded readings. arms: { name: [reading times] }. An alert
 * belongs to the incident that is open at that time. One that belongs to none
 * is false; a second one in the same incident is a duplicate.
 */
export function compareDetection(rule, path, arms) {
  if (path.length < 2) throw new TypeError("path");
  const end = utcMs(path.at(-1).at), truth = spans(timeline(rule, path).events, end), out = {};
  for (const [name, times] of Object.entries(arms)) {
    if (times.some((t, i) => i && utcMs(t) <= utcMs(times[i - 1]))) throw new TypeError(`reading times in ${name} are not in order`);
    const reads = times.map((t) => { const ms = utcMs(t), p = ms === null ? null : at(path, ms); if (ms === null || ms > end) throw new TypeError(`reading time in ${name}`); return { at: t, value: p?.value ?? null, status: p ? p.status : "unavailable" }; });
    const alerts = timeline(rule, reads).events.filter((e) => e.type === "breached").map((e) => utcMs(e.at)), first = truth.map(() => null); let falseAlerts = 0, duplicates = 0;
    for (const a of alerts) { const i = truth.findIndex((s) => a >= s.from && (a < s.to || (!s.closed && a === s.to))); if (i < 0) falseAlerts++; else if (first[i] === null) first[i] = a; else duplicates++; }
    const delays = first.map((f, i) => (f === null ? null : (f - truth[i].from) / 1000)), seen = delays.filter((d) => d !== null).sort((a, b) => a - b);
    out[name] = { readings: times.length, alerts: alerts.length, incidents: truth.length, detected: seen.length, missed: truth.length - seen.length, false_alerts: falseAlerts, duplicates, delay_s: delays, median_delay_s: seen.length ? (seen[Math.floor((seen.length - 1) / 2)] + seen[Math.floor(seen.length / 2)]) / 2 : null, max_delay_s: seen.at(-1) ?? null };
  }
  const names = Object.keys(out), lead = names.length === 2 ? truth.map((_, i) => { const [a, b] = names.map((n) => out[n].delay_s[i]); return a === null || b === null ? null : b - a; }) : null;
  return seal({ schema: "dsi.detection-comparison/1", rule: rule.id, incidents: truth.length, arms: out, lead_s: lead && { of: names[0], over: names[1], per_incident: lead } });
}
