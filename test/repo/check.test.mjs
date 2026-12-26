import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { checkFiles, checkOwnership, ownerOf } from "../../src/repo/check.mjs";

const ownership = checkOwnership(JSON.parse(readFileSync(new URL("../../contracts/ownership.v1.json", import.meta.url), "utf8")));
const file = (path, text = "", mode = "100644") => ({ path, text, mode });

test("the longest prefix owns a file and unknown places have no owner", () => {
  assert.equal(ownerOf(ownership, "src/index/a.mjs"), 9);
  assert.equal(ownerOf(ownership, "src/validation/a.mjs"), 25);
  assert.equal(ownerOf(ownership, "src/validation/monitoring/a.mjs"), 26);
  assert.equal(ownerOf(ownership, "src/lib/a.mjs"), 2);
  assert.equal(ownerOf(ownership, "README.md.bak"), null);
  assert.equal(ownerOf(ownership, "src/new-thing/a.mjs"), null);
  assert.throws(() => checkOwnership({ schema: "dsi.ownership.v1", paths: [{ prefix: "a/", issue: 1 }, { prefix: "a/", issue: 2 }] }), { code: "duplicate_prefix" });
});

test("issues 46 to 51 own their areas and their neighbours keep theirs", () => {
  const owned = {
    46: ["evaluation/network-coverage/a.mjs", "test/evaluation/network-coverage/a.test.mjs", "docs/network-coverage/a.md"],
    47: ["src/authority/a.mjs", "test/authority/a.test.mjs", "docs/authority/a.md"],
    48: ["test/integration/stack/a.test.mjs", "docs/integration/a.md"],
    49: ["src/planning/a.mjs", "test/planning/a.test.mjs", "docs/planning/a.md"],
    50: ["src/domain/anomalies/a.mjs", "test/domain/anomalies/a.test.mjs", "docs/anomalies/a.md"],
    51: ["src/operations/a.mjs", "test/operations/a.test.mjs", "docs/operations/a.md"],
    // Not moved by the areas above.
    2: ["docs/a.md", "docs/architecture/a.md", "contracts/a.json", "src/lib/a.mjs"],
    4: ["evaluation/protocol/a.mjs", "test/evaluation/a.test.mjs"],
    21: ["src/domain/chains/a.mjs"],
    31: ["ops/runbooks/a.md", "test/ops/a.test.mjs"],
  };
  for (const [issue, paths] of Object.entries(owned)) for (const p of paths) assert.equal(ownerOf(ownership, p), Number(issue), p);
  // Registering a part of a tree does not open the rest of it.
  for (const p of ["evaluation/a.mjs", "test/integration/a.test.mjs", "src/domain/a.mjs", "src/a.mjs"]) assert.equal(ownerOf(ownership, p), null, p);
});

test("finds private locators, credentials, links and private paths", () => {
  // Canaries are assembled here so that this file passes the check itself.
  const canaries = {
    private_drive_locator: `https://drive.google${".com"}/drive/folders/${"A1b2".repeat(5)}`,
    private_key: `-----BEGIN ${"PRIVATE KEY"}-----`,
    github_token: `ghp_${"a".repeat(36)}`,
    aws_access_key: `AKIA${"A".repeat(16)}`,
    api_key: `sk-${"x".repeat(40)}`,
  };
  for (const [problem, text] of Object.entries(canaries)) assert.deepEqual(checkFiles(ownership, [file("docs/a.md", text)]), [{ path: "docs/a.md", problem }]);
  assert.deepEqual(checkFiles(ownership, [file("docs/a", "target", "120000")]).map((f) => f.problem), ["symlink_or_submodule"]);
  assert.deepEqual(checkFiles(ownership, [file("docs/private/a.md")]).map((f) => f.problem), ["private_path"]);
  assert.deepEqual(checkFiles(ownership, [file("docs/a.md", "See https://drive.google.com for access.")]), []);
});

test("a committed package that would replace a locked dependency is found", () => {
  for (const p of ["src/contracts/node_modules/ajv/dist/2020.js", "node_modules/ajv/package.json", "src/lib/Node_Modules/a/index.js"]) assert.ok(checkFiles(ownership, [file(p)]).some((f) => f.problem === "installed_package"), p);
  for (const p of ["src/lib/node_modules.mjs", "docs/my-node_modules/a.md", "src/index/modules/a.mjs"]) assert.ok(!checkFiles(ownership, [file(p)]).some((f) => f.problem === "installed_package"), p);
});
