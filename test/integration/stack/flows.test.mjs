// Runs the end-to-end scenarios when every part they connect is in this checkout. On a single branch they
// cannot run, and the test says so. A skipped scenario is not a pass: with DSI_REQUIRE_STACK=1 it is a failure.
import test from "node:test";
import { existsSync } from "node:fs";

const PARTS = [
  "src/intake/importer.mjs", "src/knowledge/release/store.mjs", "src/index/index.mjs", "src/retrieval/retriever.mjs", "src/assistant/retrieval.mjs", "src/inference/gateway.mjs", "policy/capabilities/broker.mjs",
  "src/isolation/runner.mjs", "src/review/verify.mjs", "src/orchestration/store.mjs", "src/engineering/repair.mjs", "src/connectors/github/packet.mjs", "src/validation/replay.mjs", "src/domain/risk/contagion.mjs",
];
const missing = PARTS.filter((p) => !existsSync(new URL(`../../../${p}`, import.meta.url)));
if (!missing.length) await import("./flows.mjs");
else test("end-to-end scenarios", { skip: process.env.DSI_REQUIRE_STACK === "1" ? false : `NOT RUN, parts missing in this checkout: ${missing.join(", ")}` }, () => { throw new Error(`parts missing: ${missing.join(", ")}`); });
