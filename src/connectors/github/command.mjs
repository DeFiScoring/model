import { readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../../lib/errors.mjs";
import { digest, pretty } from "../../lib/canonical.mjs";
import { storeDir } from "../../lib/state-dir.mjs";
import { checkOwnership } from "../../repo/check.mjs";
import { createClient, httpTransport, recordingTransport, replayTransport } from "./client.mjs";
import { collect } from "./snapshot.mjs";
import { buildPacket, invalidations } from "./packet.mjs";

export const name = "github";
export const summary = "Read-only GitHub evidence: github record|packet|check --request FILE [--recording FILE] [--packet FILE] [--at UTC] [--allow-network]";

const json = (p) => { try { return JSON.parse(readFileSync(p, "utf8")); } catch { return fail("usage", "unreadable_input"); } };
const FIELDS = ["schema", "repo", "issue", "pull", "required", "artifacts", "scope", "profile", "budget", "max_age_ms", "ownership"];

function request(file) {
  const r = json(file ?? fail("usage", "request_required"));
  if (r.schema !== "dsi.github-request.v1" || Object.keys(r).some((k) => !FIELDS.includes(k))) fail("usage", "bad_request");
  if (!Number.isInteger(r.issue) || !(r.max_age_ms > 0) || !["read", "write", "exclude"].every((k) => Array.isArray(r.scope?.[k]))) fail("usage", "bad_request");
  if (![...(r.required ?? [])].every((c) => typeof c?.name === "string" && /^\.github\/workflows\/[\w.-]+$/.test(c?.workflow))) fail("usage", "bad_required_check");
  return r;
}

export async function run(argv, io) {
  const { values: v, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { request: { type: "string" }, recording: { type: "string" }, packet: { type: "string" }, at: { type: "string" }, "allow-network": { type: "boolean" } } });
  const [action] = positionals;
  if (!["record", "packet", "check"].includes(action)) fail("usage", "unknown_action", "record, packet or check");
  const r = request(v.request);
  const snapshotWith = (transport) => collect(createClient({ repo: r.repo, transport }), { issue: r.issue, pull: r.pull ?? null, required: r.required ?? [], artifacts: r.artifacts ?? [] });
  if (action === "record") {
    if (!v["allow-network"]) fail("refused", "network_not_allowed", "pass --allow-network to read api.github.com");
    const log = [];
    const { digest: d } = await snapshotWith(recordingTransport(httpTransport({ token: process.env.DSI_GITHUB_READ_TOKEN || null }), log));
    const file = path.join(storeDir("github"), `${digest(log)}.json`);
    writeFileSync(`${file}.tmp`, JSON.stringify(log), { mode: 0o600 });
    renameSync(`${file}.tmp`, file);
    io.out(pretty({ recording: file, responses: log.length, snapshot_digest: d }));
    return EXIT.ok;
  }
  const { snapshot } = await snapshotWith(replayTransport(json(v.recording ?? fail("usage", "recording_required"))));
  const at = v.at ?? new Date().toISOString();
  const ownership = r.ownership ? checkOwnership(json(r.ownership)) : null;
  if (action === "packet") {
    const { packet } = buildPacket(snapshot, { scope: r.scope, profile: r.profile, budget: r.budget, maxAgeMs: r.max_age_ms, at, ownership });
    io.out(pretty(packet));
    return packet.status === "ready" ? EXIT.ok : EXIT.refused;
  }
  const reasons = invalidations(json(v.packet ?? fail("usage", "packet_required")), snapshot, { at, maxAgeMs: r.max_age_ms, ownership });
  io.out(pretty({ valid: !reasons.length, reasons }));
  return reasons.length ? EXIT.drift : EXIT.ok;
}
