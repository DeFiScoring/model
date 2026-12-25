// Writes the tabs the website contract covers as the CSV bundle its importer
// reads (intel.register-export-manifest v1). Displayed values only.
import { sha256, fail } from "../../src/intake/kit.mjs";
import { toCsv } from "../../src/intake/parsers/csv.mjs";

export function toUpstreamBundle({ reconciliation, rows, exported_at, exported_by, register_id = "local-ai-intelligence-master-register", contract_version = 2, contract_tabs }) {
  if (!reconciliation.no_silent_omissions) fail("reconciliation_incomplete");
  const files = new Map(); const sheets = [];
  for (const l of reconciliation.lines) {
    if (l.disposition !== "import" || !contract_tabs.includes(l.title)) continue;
    const data = rows.get(l.index); const width = data[0].cells.at(-1).c;
    const table = data.map((r) => { const a = Array(Math.max(width, r.cells.at(-1).c)).fill(""); for (const c of r.cells) a[c.c - 1] = c.v; return a; });
    const bytes = new TextEncoder().encode(toCsv(table));
    const file = `${l.title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.csv`;
    files.set(file, bytes);
    sheets.push({ name: l.title, file, sha256: sha256(bytes), rows: table.slice(1).filter((r) => r.some((v) => v.trim())).length, bytes: bytes.length });
  }
  const manifest = { schema: "intel.register-export-manifest", version: 1, register_id, method: "offline-export", exported_at, exported_by, contract_version, sheets };
  return { manifest, manifestBytes: new TextEncoder().encode(JSON.stringify(manifest, null, 2)), files };
}
