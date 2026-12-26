// Rebuilds the manifests of the frozen evaluation sets and compares them.
// `--write` writes the manifest of the fourth set. The first three are only ever compared:
// their results have been used, so they must not change any more.
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { digest, pretty } from "../../../../src/lib/canonical.mjs";
import { CONFIRMATION_CASES, confirmationScenario } from "./confirmation.mjs";
import { CASES, evaluationScenario } from "./families.mjs";
import { FOURTH_CASES, fourthScenario } from "./fourth.mjs";
import { THIRD_CASES, thirdScenario } from "./third.mjs";

export const SETS = Object.freeze([
  { name: "evaluation", file: new URL("./manifest.v1.json", import.meta.url), cases: CASES, scenario: evaluationScenario, writable: false },
  { name: "confirmation", file: new URL("./confirmation.v1.json", import.meta.url), cases: CONFIRMATION_CASES, scenario: confirmationScenario, writable: false },
  { name: "third", file: new URL("./third.v1.json", import.meta.url), cases: THIRD_CASES, scenario: thirdScenario, writable: false },
  { name: "fourth", file: new URL("./fourth.v1.json", import.meta.url), cases: FOURTH_CASES, scenario: fourthScenario, writable: true },
]);

export function buildManifest(set = SETS[0]) {
  const cases = set.cases.map(({ family, seed }) => {
    const { records, labels } = set.scenario({ family, seed });
    return { family, seed, records: records.length, labels: labels.length, records_sha256: digest(records), labels_sha256: digest(labels) };
  });
  const sum = (field) => cases.reduce((n, c) => n + c[field], 0);
  const counts = { families: new Set(cases.map((c) => c.family)).size, cases: cases.length, records: sum("records"), labels: sum("labels") };
  return { schema: "dsi.anomaly-evaluation-manifest/1", counts, cases, total_sha256: digest({ counts, cases }) };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) for (const set of SETS) {
  const manifest = buildManifest(set), bytes = pretty(manifest);
  if (set.writable && process.argv.includes("--write")) writeFileSync(set.file, bytes);
  const same = readFileSync(set.file, "utf8") === bytes;
  console.log(`${same ? "frozen" : "CHANGED"} ${set.name} ${manifest.total_sha256}`);
  if (!same) process.exitCode = 1;
}
