// Asks a lock file whether another package would refuse a new version. It installs nothing and asks no registry.
import { compare } from "../../lib/canonical.mjs";

const parse = (v) => /^(\d+)\.(\d+)\.(\d+)$/.exec(v)?.slice(1).map(Number) ?? null;
const cmp = (a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2];
/** true, false, or null for a range that this small reader does not know. Unknown is never "fits". */
export function satisfies(version, range) {
  const v = parse(version); if (!v || typeof range !== "string") return null;
  const parts = range.split("||").map((p) => p.trim()).map((p) => {
    if (p === "*") return true;
    const m = /^(\^|~|>=|<|)(\d+)(?:\.(\d+))?(?:\.(\d+))?$/.exec(p); if (!m) return null;
    const at = [Number(m[2]), Number(m[3] ?? 0), Number(m[4] ?? 0)], c = cmp(v, at);
    if (m[1] === ">=") return c >= 0; if (m[1] === "<") return c < 0;
    if (m[1] === "" && m[4] !== undefined) return c === 0;
    const same = m[1] === "^" ? (at[0] ? 1 : at[1] ? 2 : 3) : m[3] === undefined ? 1 : 2;
    return c >= 0 && v.slice(0, same).every((n, i) => n === at[i]);
  });
  return parts.includes(true) ? true : parts.includes(null) ? null : false;
}
/** [{ by, range, fits }] for every installed package that names `name` and does not clearly accept `to`. */
export function conflicts(files, { package: name, from, to }) {
  let lock, manifest;
  // Without a lock file nobody knows what other packages ask for. When there is no other package, nothing can refuse.
  if (!files.has("package-lock.json")) try {
    const m = JSON.parse(files.get("package.json")), all = Object.assign({}, m.dependencies, m.devDependencies, m.optionalDependencies, m.peerDependencies);
    if (Object.keys(all).length === 1 && Object.hasOwn(all, name) && !m.overrides && !m.workspaces) return all[name] === from ? [] : [{ by: "package.json", range: all[name], fits: satisfies(from, all[name]) ? null : false }];
  } catch { /* The next line reports a manifest that cannot be read. */ }
  try { lock = JSON.parse(files.get("package-lock.json")); manifest = JSON.parse(files.get("package.json")); } catch { return [{ by: "package-lock.json", range: null, fits: null }]; }
  const here = lock.packages?.[`node_modules/${name}`]?.version;
  if (here !== from || !(name in { ...manifest.dependencies, ...manifest.devDependencies })) return [{ by: "package.json", range: here ?? null, fits: false }];
  return Object.entries(lock.packages).filter(([p]) => p !== "").flatMap(([p, x]) => ["dependencies", "peerDependencies"].flatMap((k) => (Object.hasOwn(x[k] ?? {}, name) ? [{ by: p.replace(/^.*node_modules\//, ""), range: x[k][name], fits: satisfies(to, x[k][name]) }] : []))).filter((x) => x.fits !== true).sort((a, b) => compare(a.by, b.by));
}
