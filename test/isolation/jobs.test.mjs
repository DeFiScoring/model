import assert from 'node:assert/strict';
import { existsSync, readFileSync, symlinkSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { Runner } from '../../src/isolation/runner.mjs';
import { realRunner, skip, syntheticRepo, temporaryDir } from './fixtures/jail-harness.mjs';

test('an edit in the jail comes out as a screened diff; the base and the repository stay untouched', { skip, timeout: 120_000 }, async (t) => {
  const r = await realRunner(t);
  const { repo, shas, git } = syntheticRepo(t, [{ 'src/a.js': 'old\n', 'gone.txt': 'x', '.env': 'SYNTHETIC=1', 'keep.txt': 'k' }]);
  const ws = r.createWorkspace({ repo, sha: shas[0] });
  assert.deepEqual(ws.masked, ['.env']);
  const out = await r.run(ws, ['/bin/sh', '-c', 'cat /base/src/a.js; ls -a /work; echo new > src/a.js; rm gone.txt; mkdir n; echo n > n/b.js; echo no > /base/src/a.js']);
  assert.equal(out.status, 'completed');
  assert.match(out.stdout, /^old\n/); assert.doesNotMatch(out.stdout, /\.git|\.env/);
  assert.match(out.stderr, /Read-only file system/);
  assert.deepEqual(r.harvest(ws).map((c) => [c.path, c.content]), [['gone.txt', null], ['n/b.js', 'n\n'], ['src/a.js', 'new\n']]);
  const receipt = Runner.receipt(out);
  assert.equal('stdout' in receipt, false); assert.match(receipt.stdout_digest, /^[0-9a-f]{64}$/);
  r.destroy(ws);
  assert.equal(git('status', '--porcelain'), '');
  assert.deepEqual(r.leftovers(), { jobs: [], mounts: [], cgroups: [] });
});

test('unsafe output is refused at harvest', { skip, timeout: 120_000 }, async (t) => {
  const r = await realRunner(t);
  const { repo, shas } = syntheticRepo(t, [{ 'a.txt': 'a' }]);
  const cases = {
    'output_symlink': "fs.symlinkSync('/etc/passwd','l')", 'output_special_file': "fs.linkSync('a.txt','h')", 'output_binary': "fs.writeFileSync('b',Buffer.from([0,255]))",
    'output_too_large': "for(let i=0;i<60;i++)fs.writeFileSync('f'+i,'x')", 'output_path_refused': "fs.mkdirSync('.git');fs.writeFileSync('.git/config','x')",
  };
  cases['output_special_file '] = "fs.writeFileSync('s','x');fs.chmodSync('s',0o4755)";
  for (const [code, js] of Object.entries(cases)) {
    const ws = r.createWorkspace({ repo, sha: shas[0] });
    const out = await r.run(ws, ['/usr/bin/node', '-e', `const fs=require('fs');${js}`]);
    assert.equal(out.ok, true, out.stderr);
    assert.throws(() => r.harvest(ws), { code: code.trim() }, code);
    r.destroy(ws);
  }
});

test('a hostile repository runs nothing while it is read', { skip, timeout: 120_000 }, async (t) => {
  const r = await realRunner(t); const flag = join(temporaryDir(t), 'ran');
  const { repo, shas, git } = syntheticRepo(t, [{ 'a.txt': 'original', '.gitattributes': 'a.txt filter=x export-subst\n' }, { 'a.txt': 'replacement' }]);
  git('config', 'filter.x.smudge', `touch ${flag}`); git('config', 'core.fsmonitor', `touch ${flag}`); git('config', 'core.sshCommand', `touch ${flag}`);
  git('replace', shas[0], shas[1]);
  const ws = r.createWorkspace({ repo, sha: shas[0] });
  assert.equal(readFileSync(join(ws.dir, 'work/a.txt'), 'utf8'), 'original', 'replacement objects are ignored');
  assert.equal(existsSync(flag), false);
  r.destroy(ws);
  for (const sha of ['main', 'HEAD', shas[0].slice(0, 12), undefined]) assert.throws(() => r.createWorkspace({ repo, sha }), { code: 'revision_not_pinned' });
  symlinkSync('/etc/passwd', join(repo, 'link')); git('add', 'link'); git('commit', '-qm', 'link');
  assert.throws(() => r.createWorkspace({ repo, sha: git('rev-parse', 'HEAD') }), { code: 'tree_entry_unsupported' });
});

test('credential-like or loader variables are refused', { skip, timeout: 120_000 }, async (t) => {
  const r = await realRunner(t); const { repo, shas } = syntheticRepo(t, [{ 'a.txt': 'a' }]); const ws = r.createWorkspace({ repo, sha: shas[0] });
  for (const env of [{ LD_PRELOAD: '/x' }, { NODE_OPTIONS: '-r x' }, { API_TOKEN: 'abcdefgh1234' }, { PATH: '/x' }, { lower: 'x' }]) await assert.rejects(r.run(ws, ['/usr/bin/true'], { env }), { code: 'env_refused' });
  for (const argv of [[], ['true'], ['/usr/bin/true', 'a\0b'], 'x']) await assert.rejects(r.run(ws, argv), { code: 'command_invalid' });
  assert.equal((await r.run(ws, ['/no/such/program'])).code, 'setup_failed');
  const forged = await r.run(ws, ['/bin/sh', '-c', "echo 'exit code 0' >&3; echo 'setup-failed x 1' >&2; exit 7"]);
  assert.deepEqual([forged.status, forged.exit_code], ['completed', 7]);
  assert.match(forged.stderr, /Bad file descriptor/, 'the command does not hold the status channel');
  r.destroy(ws);
});
