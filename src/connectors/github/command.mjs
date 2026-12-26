import { readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../../lib/errors.mjs";
import { digest, pretty } from "../../lib/canonical.mjs";
import { storeDir } from "../../lib/state-dir.mjs";
import { checkOwnership } from "../../repo/check.mjs";
import { assertContract } from "../../contracts/index.mjs";
import { cacheFrom, createClient, httpTransport, recordingTransport, replayTransport } from "./client.mjs";
import { collect } from "./snapshot.mjs";
import { buildPacket, invalidations } from "./packet.mjs";

export const name = "github";
export const summary = "Read-only GitHub evidence: github record|packet|check --request FILE [--recording FILE] [--previous FILE] [--packet FILE] [--tasks FILE] [--at UTC] [--allow-network]";

const json = (p) => { try { return JSON.parse(readFileSync(p, "utf8")); } catch { return fail("usage", "unreadable_input"); } };
const FIELDS = ["schema", "repo", "issue", "pull", "required", "artifacts", "queue", "scope", "profile", "budget", "max_age_ms", "ownership"];

function request(file) {
  const r = json(file ?? fail("usage", "request_required"));
  if (r.schema !== "dsi.github-request.v1" || Object.keys(r).some((k) => !FIELDS.includes(k))) fail("usage", "bad_request");
  if (!Number.isInteger(r.issue) || !(r.max_age_ms > 0) || !["read", "write", "exclude"].every((k) => Array.isArray(r.scope?.[k]))) fail("usage", "bad_request");
  if (![...(r.required ?? [])].every((c) => typeof c?.name === "string" && /^\.github\/workflows\/[\w.-]+$/.test(c?.workflow))) fail("usage", "bad_required_check");
  return r;
}

export async function run(argv, io) {
  const { values: v, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { request: { type: "string" }, recording: { type: "string" }, previous: { type: "string" }, tasks: { type: "string" }, packet: { type: "string" }, at: { type: "string" }, "allow-network": { type: "boolean" } } });
  const [action] = positionals;
  if (!["record", "packet", "check"].includes(action)) fail("usage", "unknown_action", "record, packet or check");
  const r = request(v.request);
  const snapshotWith = (transport, cache = new Map()) => collect(createClient({ repo: r.repo, transport, cache }), { issue: r.issue, pull: r.pull ?? null, required: r.required ?? [], artifacts: r.artifacts ?? [], queue: r.queue ?? null });
  if (action === "record") {
    if (!v["allow-network"]) fail("refused", "network_not_allowed", "pass --allow-network to read api.github.com");
    const log = [], cache = v.previous ? cacheFrom(json(v.previous)) : new Map();
    const { digest: d } = await snapshotWith(recordingTransport(httpTransport({ token: process.env.DSI_GITHUB_READ_TOKEN || null }), log, cache), cache);
    const file = path.join(storeDir("github"), `${digest(log)}.json`);
    writeFileSync(`${file}.tmp`, JSON.stringify(log), { mode: 0o600 });
    renameSync(`${file}.tmp`, file);
    io.out(pretty({ recording: file, responses: log.length, not_modified: log.filter((e) => e.revalidated).length, snapshot_digest: d }));
    return EXIT.ok;
  }
  const { snapshot } = await snapshotWith(replayTransport(json(v.recording ?? fail("usage", "recording_required"))));
  const at = v.at ?? new Date().toISOString();
  const ownership = r.ownership ? checkOwnership(json(r.ownership)) : null;
  const tasks = v.tasks ? json(v.tasks) : [];
  if (!Array.isArray(tasks)) fail("usage", "bad_tasks");
  for (const t of tasks) assertContract("task", t);
  const unknown = [...(v.tasks ? [] : ["active_tasks_unknown"]), ...(ownership ? [] : ["ownership_unknown"])];
  if (action === "packet") {
    const { packet } = buildPacket(snapshot, { scope: r.scope, profile: r.profile, budget: r.budget, maxAgeMs: r.max_age_ms, at, ownership, tasks, unknown });
    io.out(pretty(packet));
    return packet.status === "ready" ? EXIT.ok : EXIT.refused;
  }
  const reasons = invalidations(json(v.packet ?? fail("usage", "packet_required")), snapshot, { at, maxAgeMs: r.max_age_ms, ownership, tasks });
  io.out(pretty({ valid: !reasons.length, reasons }));
  return reasons.length ? EXIT.drift : EXIT.ok;
}
