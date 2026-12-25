// Shared set-up for tests that need the real jail. Without root on a Linux
// VM they are skipped and say so; with DSI_REQUIRE_ISOLATION=1 (CI) a host
// that cannot run them is a failure instead.
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { after } from 'node:test';
import { hostFacts, killCgroup, removeCgroup, unmountUnder } from '../../../src/isolation/host.mjs';
import { hostRefusals, prepareRunner } from '../../../src/isolation/runner.mjs';

export const DISPOSABLE = Object.freeze({ vm_is_disposable: true, attested_by: 'synthetic-test-operator' });
const refusals = hostRefusals(hostFacts(), DISPOSABLE);
export const skip = refusals.length && process.env.DSI_REQUIRE_ISOLATION !== '1' ? `NOT RUN, isolation unqualified on this host: ${refusals.join(', ')}` : false;

export function temporaryDir(t) {
  const dir = mkdtempSync(join(tmpdir(), 'dsi-iso-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}
let shared = null; let sharedDir = null;
// Registered while the file loads: inside a test it would run when that test ends.
after(async () => {
  if (!shared) return;
  try { (await shared).close(); } catch { /* it never qualified */ }
  unmountUnder(sharedDir); rmSync(sharedDir, { recursive: true, force: true });
});
/** One qualified runner per test file. A job that a failed test leaves behind is removed after that test. */
export async function realRunner(t) {
  if (!shared) {
    sharedDir = mkdtempSync(join(tmpdir(), 'dsi-iso-')); const stateDir = join(sharedDir, 'state');
    shared = prepareRunner({ stateDir, disposable: DISPOSABLE }).then((r) => Object.assign(r, { stateDir }));
  }
  const runner = await shared; const jobs = join(runner.stateDir, 'jobs');
  t.after(() => { for (const id of readdirSync(jobs)) { killCgroup(id); removeCgroup(id); unmountUnder(join(jobs, id)); rmSync(join(jobs, id), { recursive: true, force: true }); } });
  return runner;
}
export function syntheticRepo(t, commits) {
  const repo = temporaryDir(t);
  const git = (...a) => execFileSync('git', ['-c', 'user.name=synthetic', '-c', 'user.email=synthetic@example.com', '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', '-C', repo, ...a], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
  git('init', '-q', '-b', 'main');
  const shas = commits.map((files, i) => {
    for (const [p, c] of Object.entries(files)) {
      if (c === null) rmSync(join(repo, p)); else { mkdirSync(dirname(join(repo, p)), { recursive: true }); writeFileSync(join(repo, p), c); }
    }
    git('add', '-A', '-f'); git('commit', '-q', '--allow-empty', '-m', `commit ${i}`);
    return git('rev-parse', 'HEAD');
  });
  return { repo, shas, git };
}
