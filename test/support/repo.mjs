// Synthetic Git repositories for tests. Fixed identity and dates, so commit IDs are reproducible.
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const ENV = {
  PATH: process.env.PATH, HOME: "/nonexistent", GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null",
  GIT_AUTHOR_NAME: "Synthetic", GIT_AUTHOR_EMAIL: "synthetic@example.invalid", GIT_AUTHOR_DATE: "2026-01-01T00:00:00Z",
  GIT_COMMITTER_NAME: "Synthetic", GIT_COMMITTER_EMAIL: "synthetic@example.invalid", GIT_COMMITTER_DATE: "2026-01-01T00:00:00Z",
};

export function tempDir(t, prefix = "dsi-test-") {
  const dir = mkdtempSync(path.join(tmpdir(), prefix));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}

export function syntheticRepo(t) {
  const dir = tempDir(t, "dsi-repo-");
  const git = (...args) => execFileSync("git", ["-C", dir, ...args], { env: ENV, encoding: "utf8" }).trim();
  git("init", "-q", "-b", "main");
  const put = (file, content) => { mkdirSync(path.dirname(path.join(dir, file)), { recursive: true }); writeFileSync(path.join(dir, file), content); };
  return {
    dir, git, put,
    /** Writes files (null deletes, { link } makes a symlink) and commits. Returns the commit ID. */
    commit(files, message = "change") {
      for (const [file, content] of Object.entries(files)) {
        if (content === null) { rmSync(path.join(dir, file), { recursive: true }); continue; }
        if (typeof content === "object" && !Buffer.isBuffer(content)) { mkdirSync(path.dirname(path.join(dir, file)), { recursive: true }); symlinkSync(content.link, path.join(dir, file)); continue; }
        put(file, content);
      }
      git("add", "-A");
      git("commit", "-q", "--allow-empty", "--no-verify", "-m", message);
      return git("rev-parse", "HEAD");
    },
  };
}
