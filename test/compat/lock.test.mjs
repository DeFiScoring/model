import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import { buildLock, checkMap, drift } from "../../src/compat/lock.mjs";
import { run } from "../../src/compat/command.mjs";
import { importGate, reviewSubject } from "../../src/compat/gate.mjs";
import { renderMatrix } from "../../src/compat/render.mjs";
import { digest, pretty } from "../../src/lib/canonical.mjs";
import { syntheticRepo } from "../support/repo.mjs";
import { samples } from "../support/samples.mjs";

const C = "tools/intel/contracts/a.v1.json";
const M = "tools/intel/lib/a.mjs";
const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), "utf8");

function fixture(t) {
  const r = syntheticRepo(t);
  const canary = path.join(r.dir, "canary");
  const base = r.commit({
    [C]: '{"status":"accepted"}', [M]: `import fs from "node:fs"; fs.writeFileSync(${JSON.stringify(canary)}, "ran");\n`, "test/a.mjs": "// t\n",
    "tools/intel/lib/b.mjs": "export const b = 1;\n", "test/b.mjs": "// t\n",
  });
  r.git("checkout", "-q", "-b", "pending");
  const head = r.commit({ "tools/intel/lib/c.mjs": "export const c = 1;\n", "tools/intel/lib/b.mjs": "export const b = 2;\n" });
  r.git("checkout", "-q", "main");
  const cap = (n, artifacts) => ({ id: `INT-00${n}`, website_issue: 1000 + n, title: `Capability ${n}`, title_source: "synthetic", artifacts, consumers: [n + 1], known_gaps: [] });
  const map = {
    schema: "dsi.compat-map.v1", product: { repo: "example/product", baseline: base }, pull_requests: [{ number: 7, head }],
    licence: { disposition: "unreviewed", note: "synthetic" }, related: [{ path: "README.md", consumers: [9] }],
    capabilities: [cap(1, [C, M, "test/a.mjs"]), cap(2, ["tools/intel/lib/b.mjs", "test/b.mjs"]), cap(3, ["tools/intel/lib/c.mjs"]), cap(4, ["tools/intel/lib/gone.mjs"])],
  };
  return { r, map, canary, base, build: () => buildLock(r.dir, map, { count: 4 }) };
}

test("classifies implemented, provisional, unmerged and missing without running upstream code", (t) => {
  const f = fixture(t);
  const lock = f.build();
  assert.deepEqual(lock.capabilities.map((c) => c.state), ["implemented", "provisional", "unmerged", "missing"]);
  assert.deepEqual(lock.capabilities.map((c) => c.pending_prs), [[], [7], [7], []]);
  assert.deepEqual(lock.capabilities[3].gaps.slice(0, 1), ["missing: tools/intel/lib/gone.mjs"]);
  assert.equal(existsSync(f.canary), false);
  assert.match(renderMatrix(lock), /\| INT-004 .* \| missing \|/);
});

test("the lock does not depend on map order, the work tree or the current branch", (t) => {
  const f = fixture(t);
  const first = pretty(f.build());
  f.map.capabilities.reverse();
  f.map.capabilities.forEach((c) => c.artifacts.reverse());
  f.r.put(M, "dirty");
  f.r.git("checkout", "-q", "-f", "pending");
  assert.equal(pretty(f.build()), first);
});

test("a capability with a missing declared file or unaccepted contract is not implemented", (t) => {
  const f = fixture(t);
  f.map.capabilities[0].artifacts.push("docs/intel/none.md");
  assert.equal(f.build().capabilities[0].state, "provisional");
  f.map.capabilities[0].artifacts.pop(); assert.equal(f.build().capabilities[0].state, "implemented");
  for (const [text, status] of [['{"status":"provisional"}', "provisional"], ['{}', "undeclared"], ["{", "unreadable"], ['{"status":7}', "unreadable"]]) {
    f.map.product.baseline = f.r.commit({ [C]: text }); const row = f.build().capabilities[0];
    assert.deepEqual([row.state, row.declared_statuses], ["provisional", [status]], text);
  }
});

test("text of an upstream file never reaches the lock, the matrix or the drift report", (t) => {
  const f = fixture(t), marker = "SYNTHETIC-SECRET-MARKER do not copy", before = f.build();
  f.map.product.baseline = f.r.commit({ [C]: JSON.stringify({ status: marker, note: marker }), [M]: `// ${marker}\n`, "tools/intel/lib/gone.mjs": marker });
  const lock = f.build(); assert.ok(!(pretty(lock) + renderMatrix(lock) + pretty(drift(f.r.dir, before, f.map.product.baseline))).includes("SECRET-MARKER"));
  assert.deepEqual(lock.capabilities[0].declared_statuses, ["unreadable"]);
});

test("a merged pull request leaves the pending list, and an unrelated one is refused", (t) => {
  const f = fixture(t);
  f.r.git("merge", "-q", "--no-edit", "pending"); f.map.product.baseline = f.r.git("rev-parse", "HEAD").trim();
  const lock = f.build(); assert.deepEqual([lock.pull_requests[0].merged, lock.capabilities[2].pending_prs, lock.capabilities[2].state], [true, [], "provisional"]);
  f.r.git("checkout", "-q", "--orphan", "alone"); f.map.pull_requests[0].head = f.r.commit({ "x.txt": "x" });
  assert.throws(f.build, { code: "unrelated_pull_request" });
});

test("a link is never a file, and a pull request that deletes a path does not provide it", (t) => {
  const f = fixture(t), link = "tools/intel/lib/gone.mjs"; mkdirSync(path.dirname(path.join(f.r.dir, link)), { recursive: true });
  symlinkSync("b.mjs", path.join(f.r.dir, link)); f.r.git("add", "-A"); f.r.git("commit", "-q", "-m", "link"); f.map.product.baseline = f.r.git("rev-parse", "HEAD").trim();
  assert.deepEqual([f.build().artifacts[link].presence, f.build().capabilities[3].state], ["unsupported", "missing"]);
  f.r.git("checkout", "-q", "-B", "pending"); f.map.pull_requests[0].head = f.r.commit({ [link]: null });
  assert.deepEqual([f.build().artifacts[link].presence, f.build().artifacts[link].pending_prs], ["unsupported", [7]]);
});

test("the command refuses an approved file that drifted or was not compared, and verify reports a difference", (t) => {
  const f = fixture(t), lock = f.build(), at = (n) => path.join(f.r.dir, `${n}.out`), files = { map: at("map"), lock: at("lock"), reviews: at("reviews"), matrix: at("matrix") };
  const sha256 = lock.artifacts[C].sha256, day = 86_400_000, iso = (d) => new Date(Date.now() + d * day).toISOString();
  const decision = { ...samples.decision, subject: { kind: "contract", digest: digest(reviewSubject(C, sha256, "cleared")) }, decided_at: iso(-1), expires_at: iso(1) };
  for (const [k, v] of Object.entries({ map: pretty(f.map), lock: pretty(lock), matrix: renderMatrix(lock), reviews: pretty({ reviews: [{ path: C, sha256, licence: "cleared", decision }] }) })) writeFileSync(files[k], v);
  const dsi = (...argv) => { let out = ""; const exit = run([...argv, "--website", f.r.dir], { out: (s) => { out += s; } }, { files, options: { count: 4 } }); return { exit, out }; }, reason = (r) => JSON.parse(r.out)[0].reason;
  const plain = dsi("gate", C); assert.deepEqual([plain.exit, reason(plain)], [3, "drift_not_checked"]);
  const same = dsi("gate", C, "--rev", f.base); assert.deepEqual([same.exit, reason(same)], [0, "approved"]); assert.deepEqual([JSON.parse(same.out)[0].compared_commit, JSON.parse(plain.out)[0].compared_commit], [f.base, null]);
  assert.throws(() => dsi("gate", C, "--rev", f.base, "--rev", f.base), { code: "one_revision_only" });
  const next = f.r.commit({ [C]: '{"status":"accepted" }' }), moved = dsi("gate", C, "--rev", next); assert.deepEqual([moved.exit, reason(moved)], [3, "upstream_drift"]);
  assert.equal(dsi("verify").exit, 0); writeFileSync(files.matrix, "other"); const differs = dsi("verify"); assert.deepEqual([differs.exit, differs.out.split(" ")[0]], [4, "differs"]);
});

test("refuses duplicate, absent and surplus identifiers", (t) => {
  const { map } = fixture(t);
  const change = (fn) => { const m = structuredClone(map); fn(m.capabilities); return () => checkMap(m, { count: 4 }); };
  assert.throws(change((c) => { c[1].id = "INT-001"; }), { code: "duplicate_identifier" });
  assert.throws(change((c) => { c[1].website_issue = 1001; }), { code: "duplicate_issue" });
  assert.throws(change((c) => { c.pop(); }), { code: "missing_identifier" });
  assert.throws(change((c) => { c.push({ ...c[0], id: "INT-005", website_issue: 1 }); }), { code: "unexpected_identifier" });
  assert.throws(change((c) => { c[0].artifacts.push(M); }), { code: "bad_artifacts" });
  assert.throws(change((c) => { delete c[1].website_issue; }), { code: "bad_website_issue" });
  const whole = (fn) => { const m = structuredClone(map); fn(m); return () => checkMap(m, { count: 4 }); };
  assert.throws(whole((m) => { delete m.licence; }), { code: "bad_licence" }); assert.throws(whole((m) => { m.related.push(m.related[0]); }), { code: "duplicate_related_path" });
  assert.throws(whole((m) => { m.extra_interfaces = [{ implemented_by: ["INT-999"] }]; }), { code: "unknown_identifier" });
});

test("a same-path byte change drifts only the capability that uses it", (t) => {
  const f = fixture(t);
  const lock = f.build();
  const next = f.r.commit({ [C]: '{"status":"accepted" }', "unrelated.txt": "x" });
  const d = drift(f.r.dir, lock, next);
  assert.deepEqual(d.changes, [{ path: C, change: "modified" }]);
  assert.deepEqual(d.capabilities, ["INT-001"]);
  assert.deepEqual(d.consumers, [2]);
  const later = f.r.commit({ [M]: null, "tools/intel/lib/gone.mjs": "x" });
  assert.deepEqual(Object.fromEntries(drift(f.r.dir, lock, later).changes.map((c) => [c.path, c.change])), { [C]: "modified", [M]: "removed", "tools/intel/lib/gone.mjs": "added" });
  assert.deepEqual(new Set(drift(f.r.dir, lock, later).capabilities), new Set(["INT-001", "INT-004"]));
});

test("import needs a current approval of the same bytes, and one refusal does not block another file", (t) => {
  const lock = fixture(t).build();
  const at = "2026-01-02T00:00:00Z";
  const entry = (path, licence = "cleared") => {
    const sha256 = lock.artifacts[path].sha256;
    return { path, sha256, licence, decision: { ...samples.decision, subject: { kind: "contract", digest: digest(reviewSubject(path, sha256, licence)) } } };
  };
  const gate = (rows, path = C, o = {}) => importGate(lock, { reviews: rows }, path, { at, driftedPaths: [], ...o });
  assert.equal(gate([entry(C)]).allowed, true);
  assert.equal(gate([]).reason, "review_missing");
  assert.equal(gate([entry(C)], C, { driftedPaths: [C] }).reason, "upstream_drift");
  assert.equal(gate([entry(C)], C, { driftedPaths: [M] }).allowed, true);
  assert.equal(gate([entry(C, "unreviewed")]).reason, "licence_not_cleared");
  assert.equal(gate([{ ...entry(C), sha256: "0".repeat(64) }]).reason, "review_is_for_other_bytes");
  assert.equal(gate([{ ...entry(M), path: C, sha256: lock.artifacts[C].sha256 }]).reason, "subject_changed");
  assert.equal(gate([entry(C)], C, { at: "2027-01-01T00:00:00Z" }).reason, "decision_expired");
  assert.equal(gate([entry(C)], C, { driftedPaths: null }).reason, "drift_not_checked", "nobody compared the revisions");
  assert.equal(gate([], "tools/intel/lib/c.mjs").reason, "artifact_unmerged");
  assert.equal(gate([], "tools/intel/lib/gone.mjs").reason, "artifact_missing");
  assert.equal(gate([], "constructor").reason, "not_in_lock");
});

test("the committed map, lock and matrix agree", () => {
  const map = checkMap(JSON.parse(read("compat/int-map.v1.json")));
  const lock = JSON.parse(read("compat/website.lock.json"));
  assert.equal(pretty(lock), read("compat/website.lock.json"));
  assert.equal(renderMatrix(lock), read("docs/architecture/compatibility-matrix.md"));
  assert.equal(lock.product.commit, map.product.baseline);
  assert.equal(lock.capabilities.length, 72);
  for (const c of map.capabilities) assert.deepEqual(lock.capabilities.find((l) => l.id === c.id).artifacts, [...c.artifacts].sort());
  for (const [p, a] of Object.entries(lock.artifacts)) assert.ok(a.presence === "present" ? /^[0-9a-f]{64}$/.test(a.sha256) : a.presence === "unmerged", p);
});
