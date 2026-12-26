// Persists an index outside the checkout. A partial write is never visible, and a damaged file is never used.
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { EXTRACTOR } from "./facts.mjs";

const fileOf = (dir, repo, commit) => {
  if (!/^[\w.-]+\/[\w.-]+$/.test(repo) || /(?:^|\/)\.{1,2}(?:\/|$)/.test(repo) || !/^[0-9a-f]{40}$/.test(commit)) fail("usage", "bad_index_key");
  return path.join(dir, repo.replace("/", "__"), `${commit}.json`);
};

export function saveIndex(dir, built) {
  const file = fileOf(dir, built.index.repo, built.index.commit);
  mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const { index, digest, facts, facts_digest } = built;
  const body = JSON.stringify({ index, digest, facts, facts_digest });
  const tmp = `${file}.${process.pid}.tmp`;
  try {
    writeFileSync(tmp, `${sha256(body)}\n${body}`, { mode: 0o600, flag: "wx" });
    renameSync(tmp, file);
  } finally { rmSync(tmp, { force: true }); }
  return file;
}

const intact = new WeakSet();
const freeze = (v) => { if (v !== null && typeof v === "object") { for (const k in v) freeze(v[k]); Object.freeze(v); } return v; };
/** True for an index whose bytes loadIndex() has checked. It is frozen, so it still holds the same content. */
export const isIntact = (built) => intact.has(built);

export function loadIndex(dir, repo, commit) {
  let raw;
  try { raw = readFileSync(fileOf(dir, repo, commit), "utf8"); } catch (e) { if (e.code === "ENOENT") fail("unavailable", "index_missing", "build it first"); throw e; }
  const nl = raw.indexOf("\n");
  const body = raw.slice(nl + 1);
  if (sha256(body) !== raw.slice(0, nl)) fail("drift", "index_corrupt");
  const built = JSON.parse(body);
  // Other rules give other answers, so an index of an older extractor never answers a query.
  if (built.index.extractor.digest !== EXTRACTOR.digest) fail("drift", "index_not_reusable", "the extractor changed, run a full build");
  intact.add(freeze(built));
  return built;
}
