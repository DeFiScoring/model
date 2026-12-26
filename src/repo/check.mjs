// Repository hygiene: every tracked file has an owner, and no file carries a private locator or credential.
import { compare } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";

export function ownerOf(ownership, path) {
  let best = null;
  for (const p of ownership.paths) if ((p.prefix.endsWith("/") ? path.startsWith(p.prefix) : path === p.prefix) && (!best || p.prefix.length > best.prefix.length)) best = p;
  return best?.issue ?? null;
}

export function checkOwnership(ownership) {
  if (ownership?.schema !== "dsi.ownership.v1") fail("usage", "bad_ownership");
  const prefixes = ownership.paths.map((p) => p.prefix);
  if (prefixes.some((p) => !p || p.startsWith("/") || p.includes(".."))) fail("usage", "bad_prefix");
  if (new Set(prefixes).size !== prefixes.length) fail("usage", "duplicate_prefix");
  return ownership;
}

const FORBIDDEN = [
  ["private_drive_locator", /(?:drive|docs)\.google\.com\/(?:[\w/.-]*\/)?(?:folders|d)\/[\w-]{10,}/],
  ["private_key", /-----BEGIN [A-Z ]*PRIVATE KEY-----/],
  ["github_token", /\b(?:gh[opsur]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60,})/],
  ["aws_access_key", /\b(?:AKIA|ASIA)[A-Z0-9]{16}\b/],
  ["api_key", /\bsk-[A-Za-z0-9_-]{32,}/],
];
const PRIVATE_PATH = /(?:^|\/)(?:\.dsi|private|holdout)\/|\.private\.json$|(?:^|\/)\.env/;

// Node takes a package from the nearest such directory, so a committed one replaces a locked dependency. `npm ci` keeps it, and the linter skips it.
// A file system can ignore the letter case.
const INSTALLED = /(?:^|\/)node_modules(?:\/|$)/i;

/** @param files [{ path, mode, text }] */
export function checkFiles(ownership, files) {
  const found = [];
  for (const f of files) {
    if (ownerOf(ownership, f.path) === null) found.push({ path: f.path, problem: "no_owner" });
    if (PRIVATE_PATH.test(f.path)) found.push({ path: f.path, problem: "private_path" });
    if (INSTALLED.test(f.path)) found.push({ path: f.path, problem: "installed_package" });
    if (f.mode === "120000" || f.mode === "160000") found.push({ path: f.path, problem: "symlink_or_submodule" });
    for (const [problem, re] of FORBIDDEN) if (re.test(f.text)) found.push({ path: f.path, problem });
  }
  return found.sort((a, b) => compare(a.path + a.problem, b.path + b.problem));
}
