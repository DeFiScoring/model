// Private content-addressed store, outside every Git checkout (#7).
//
//   objects/<hh>/<sha256>      original bytes and extracted text, write once
//   snapshots/<digest>.json    one immutable result per imported manifest
//   index.json                 the only mutable file, replaced by one rename
//
// An import becomes visible at the index rename. A crash before it leaves
// unreferenced objects, which the next run reuses or sweeps.
import fs from "node:fs";
import path from "node:path";
import { randomBytes } from "node:crypto";
import { stateRoot } from "../lib/state-dir.mjs";
import { canonical, DIGEST, fail, sha256 } from "./kit.mjs";

/** root is storeDir("research") in use. Symlinks are resolved first, and a path inside a checkout is refused. */
export function openStore(dir, { faults = () => {} } = {}) {
  if (!path.isAbsolute(dir)) fail("store_path", "absolute path required");
  const root = stateRoot({ DSI_HOME: dir });
  for (const d of ["objects", "snapshots", "staging"]) fs.mkdirSync(path.join(root, d), { recursive: true, mode: 0o700 });
  const fileOf = (digest) => { if (!DIGEST.test(digest)) fail("object_digest"); return path.join(root, "objects", digest.slice(0, 2), digest); };
  const writeAtomic = (file, data) => {
    const tmp = path.join(root, "staging", randomBytes(12).toString("hex"));
    const fd = fs.openSync(tmp, "wx", 0o600);
    try { fs.writeFileSync(fd, data); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
    fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
    fs.renameSync(tmp, file);
  };
  const read = (digest) => {
    let b;
    try { b = fs.readFileSync(fileOf(digest)); } catch (e) { if (e.code === "ENOENT") fail("object_missing"); throw e; }
    if (sha256(b) !== digest) fail("object_corrupt");
    return new Uint8Array(b);
  };
  return {
    root,
    putObject(data) {
      const digest = sha256(data), f = fileOf(digest);
      if (fs.existsSync(f)) { read(digest); return { digest, created: false }; }
      faults("object"); writeAtomic(f, data); return { digest, created: true };
    },
    readObject: read,
    loadIndex() {
      const f = path.join(root, "index.json");
      if (!fs.existsSync(f)) return { schema: "dsi.intake-index.v1", version: 1, snapshots: [], records: {}, aliases: [] };
      const { digest, ...body } = JSON.parse(fs.readFileSync(f, "utf8"));
      if (sha256(canonical(body)) !== digest) fail("index_corrupt");
      return body;
    },
    saveSnapshot(id, body) { faults("snapshot"); writeAtomic(path.join(root, "snapshots", `${id}.json`), canonical(body)); },
    readSnapshot: (id) => JSON.parse(fs.readFileSync(path.join(root, "snapshots", `${id}.json`), "utf8")),
    commitIndex(body) { faults("commit"); writeAtomic(path.join(root, "index.json"), canonical({ ...body, digest: sha256(canonical(body)) })); },
    /** One writer. A lock whose process is gone is taken over. */
    withLock(fn) {
      const lock = path.join(root, "writer.lock");
      try { fs.writeFileSync(lock, String(process.pid), { flag: "wx", mode: 0o600 }); } catch (e) {
        if (e.code !== "EEXIST") throw e;
        const pid = Number(fs.readFileSync(lock, "utf8")); let alive = pid !== process.pid && pid > 0;
        if (alive) try { process.kill(pid, 0); } catch (x) { alive = x.code === "EPERM"; }
        if (alive || pid === process.pid) fail("store_locked");
        fs.writeFileSync(lock, String(process.pid));
      }
      try { return fn(); } finally { fs.rmSync(lock, { force: true }); }
    },
    sweep() { for (const f of fs.readdirSync(path.join(root, "staging"))) fs.rmSync(path.join(root, "staging", f), { force: true }); },
  };
}
