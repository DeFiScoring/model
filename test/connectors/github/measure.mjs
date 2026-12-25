// Time to replay a recording and build its packet: node test/connectors/github/measure.mjs [PULL_REQUESTS] [RUNS]
import assert from "node:assert/strict";
import { createClient, recordingTransport, replayTransport } from "../../../src/connectors/github/client.mjs";
import { buildPacket } from "../../../src/connectors/github/packet.mjs";
import { collect } from "../../../src/connectors/github/snapshot.mjs";
import { digest } from "../../../src/lib/canonical.mjs";
import { print, timed } from "../../support/measure.mjs";
import { AT, REPO, pull, transport, world } from "./fake.mjs";

const REQUEST = { issue: 7, required: [{ name: "Check", workflow: ".github/workflows/ci.yml" }] };
const PLAN = { scope: { read: ["src/"], write: ["src/parser/"], exclude: [] }, profile: "repository-analyst", budget: { max_steps: 5, max_wall_ms: 1000, max_tokens: 0, max_files: 0, max_changed_lines: 0 }, maxAgeMs: 3600000, at: AT };
const build = async (t) => buildPacket((await collect(createClient({ repo: REPO, transport: t }), REQUEST)).snapshot, PLAN).packet;
const sample = async (pulls) => {
  const log = [];
  const live = await build(recordingTransport(transport(world({ pageSize: 20, pulls: Array.from({ length: pulls }, (_, i) => pull(i + 100)) })), log));
  assert.deepEqual([live.status, live.gaps], ["ready", []]);
  const saved = JSON.parse(JSON.stringify(log));
  const { ms, value } = await timed(() => build(replayTransport(saved)));
  assert.equal(digest(value), digest(live));
  return { replay: ms };
};
await print({ name: "GitHub replay", unit: "open pull requests", size: 200, runs: 20, sample });
