// Child of the race test: asks N times for the same effect, each time through a new connection.
import { Ledger } from "../../src/operations/ledger.mjs";
import { operationKey } from "../../src/operations/operations.mjs";

const [dir, anchorDir, wf, fence, now, n] = process.argv.slice(2);
const args = { branch: "dsi/kit-0/work", sha: "a".repeat(40) };
const out = [];
for (let i = 0; i < Number(n); i++) {
  const l = new Ledger({ dir, anchorDir });
  try { l.intend(wf, Number(fence), { key: operationKey(wf, "create_branch", args), kind: "create_branch", args, grant: "g" }, Number(now)); out.push("granted"); } catch (e) { out.push(e.code); } finally { l.close(); }
}
console.log(JSON.stringify(out));
