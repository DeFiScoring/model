import { tempDir } from "../../support/repo.mjs";
import { sha256 } from "../../../src/intake/kit.mjs";
export const key = (n) => `src_${sha256(n).slice(0, 32)}`;
export const bytes = (s) => (typeof s === "string" ? new TextEncoder().encode(s) : s);
export const tmpStore = (t) => tempDir(t);
/** Adds a synthetic reviewer to each imported tab that does not name one. */
const reviewed = (tabs) => Object.fromEntries(Object.entries(tabs).map(([k, t]) => [k, t.disposition === "import" ? { reviewer: "synthetic-reviewer", reviewed_at: "2026-01-09T00:00:00Z", ...t } : t]));
/** members: [{ path, data, source?, ...overrides }] */
export function makeExport(members, { id = "syn-1", at = "2026-01-10T00:00:00Z" } = {}) {
  const files = new Map();
  const manifest = { schema: "dsi.export-manifest.v1", version: 1, export_id: id, exported_at: at, exported_by: "synthetic-exporter", members: members.map(({ data, source, ...m }) => {
    const b = bytes(data); files.set(m.path, b);
    return { bytes: b.length, sha256: sha256(b), source_key: key(source ?? m.path), revision: `rev_${sha256(b).slice(0, 8)}`, modified_at: "2026-01-09T00:00:00Z", parent_key: null, access_class: "programme-internal", disposition: "import", source_state: "proposed", ...m, ...(m.tabs ? { tabs: reviewed(m.tabs) } : {}) };
  }) };
  return { manifest, manifestBytes: bytes(JSON.stringify(manifest)), files, imported_at: at > "2026-01-11T00:00:00Z" ? at : "2026-01-11T00:00:00Z" };
}
