// Test-only: a process that is killed while it holds a store lock.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";

export const LOCK = new URL("../../../src/intake/lock.mjs", import.meta.url).href;
export function killedWriter(file) {
  const r = spawnSync(process.execPath, ["--no-warnings", "--input-type=module", "-e", `import { withLock } from ${JSON.stringify(LOCK)}; withLock(${JSON.stringify(file)}, () => process.kill(process.pid, "SIGKILL"));`]);
  assert.equal(r.signal, "SIGKILL");
}
