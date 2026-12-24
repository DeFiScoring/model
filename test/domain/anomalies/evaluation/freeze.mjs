// Rebuilds the manifest of the frozen evaluation set and compares it. `--write` writes it.
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { digest, pretty } from "../../../../src/lib/canonical.mjs";
import { CASES, evaluationScenario } from "./families.mjs";

const FILE = new URL("./manifest.v1.json", import.meta.url);

export function buildManifest() {
  const cases = CASES.map(({ family, seed }) => {
    const { records, labels } = evaluationScenario({ family, seed });
    return { family, seed, records: records.length, labels: labels.length, records_sha256: digest(records), labels_sha256: digest(labels) };
  });
  const sum = (field) => cases.reduce((n, c) => n + c[field], 0);
  const counts = { families: new Set(cases.map((c) => c.family)).size, cases: cases.length, records: sum("records"), labels: sum("labels") };
  return { schema: "dsi.anomaly-evaluation-manifest/1", counts, cases, total_sha256: digest({ counts, cases }) };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const manifest = buildManifest(), bytes = pretty(manifest);
  if (process.argv.includes("--write")) writeFileSync(FILE, bytes);
  const same = readFileSync(FILE, "utf8") === bytes;
  console.log(`${same ? "frozen" : "CHANGED"} ${manifest.total_sha256}`);
  if (!same) process.exitCode = 1;
}
