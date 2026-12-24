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
