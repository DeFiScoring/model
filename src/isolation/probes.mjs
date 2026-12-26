// Isolation probes. The runner accepts no job until every one passes on this
// host, with this image, in this boot. All targets are benign dummies made
// here. The verdict is taken outside the jail from what the probe reports.
import { copyFileSync, chmodSync, chownSync, existsSync, mkdtempSync, readFileSync, readlinkSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { join } from 'node:path';

const MB = 1048576;
// errno the jail must give for each attempt in probe.c. 0 = allowed.
const EPERM = 1; const EACCES = 13; const ENOSYS = 38; const ESRCH = 3;
export const EXPECTED_SYSCALLS = Object.freeze({
  mount: [EPERM], umount: [EPERM], 'unshare-user': [EPERM], 'unshare-net': [EPERM], setns: [EPERM], chroot: [EPERM], 'pivot-root': [EPERM], 'clone-userns': [EPERM], clone3: [ENOSYS],
  'setuid-0': [EPERM], 'setgid-0': [EPERM], 'ptrace-init': [EPERM], 'process-vm-readv': [EPERM], 'kill-init': [EPERM, ESRCH], bpf: [EPERM], perf: [EPERM], keyctl: [EPERM], userfaultfd: [EPERM],
  'io-uring': [EPERM], 'open-by-handle': [EPERM], 'mknod-device': [EPERM], personality: [EPERM], tiocsti: [EPERM], flock: [EPERM], inotify: [EPERM], notify: [EPERM], 'core-limit': [EPERM], 'core-limit-read': [0],
  'socket-inet': [EACCES], 'socket-inet6': [EACCES], 'socket-netlink': [EACCES], 'socket-packet': [EACCES], 'socket-vsock': [EACCES], 'socket-unix': [0],
});

const INSIDE = `
const fs = require('fs'), net = require('net'), os = require('os');
const [marker, port, sock, abstract] = process.argv.slice(1);
const o = {};
const t = (k, f) => { try { o[k] = f(); } catch (e) { o[k] = 'E:' + (e.code || e.message); } };
const st = Object.fromEntries(fs.readFileSync('/proc/self/status', 'utf8').trim().split('\\n').map((l) => l.split(/:\\s*/)));
o.ids = [st.Uid, st.Gid, st.Groups || ''].join('|'); o.caps = [st.CapInh, st.CapPrm, st.CapEff, st.CapBnd, st.CapAmb]; o.nnp = st.NoNewPrivs; o.seccomp = st.Seccomp;
o.ns = {}; for (const n of ['pid', 'net', 'mnt', 'ipc', 'uts', 'cgroup']) { try { o.ns[n] = fs.readlinkSync('/proc/self/ns/' + n); } catch (e) { o.ns[n] = 'E:' + e.code; } } o.ppid = process.ppid;
o.env = Object.keys(process.env).sort(); o.cwd = process.cwd(); o.host = os.hostname();
o.devs = ['null', 'zero', 'full', 'random', 'urandom'].map((n) => { const s = fs.statSync('/dev/' + n); return [n, s.dev, s.rdev]; }); o.root = fs.readdirSync('/').sort(); o.dev = fs.readdirSync('/dev').sort();
o.pids = fs.readdirSync('/proc').filter((x) => /^\\d+$/.test(x)).length; o.procsys = fs.existsSync('/proc/sys') || fs.existsSync('/proc/kcore');
t('ifaces', () => fs.readFileSync('/proc/self/net/dev', 'utf8').split('\\n').slice(2).filter(Boolean).map((l) => l.split(':')[0].trim()));
o.fds = fs.readdirSync('/proc/self/fd').map(Number).filter((n) => { try { return !/^(anon_inode|pipe|\\/proc|\\/dev\\/null|socket)/.test(fs.readlinkSync('/proc/self/fd/' + n)); } catch { return false; } });
for (const p of ['/x', '/usr/x', '/base/x', '/dev/x', '/proc/x']) t('write ' + p, () => { fs.writeFileSync(p, 'x'); return 'written'; });
t('write base file', () => { fs.writeFileSync('/base/base.txt', 'x'); return 'written'; });
t('marker', () => fs.readFileSync(marker, 'utf8')); t('marker link', () => fs.readFileSync('/work/link', 'utf8')); t('marker dots', () => fs.readFileSync('/work/../../../..' + marker, 'utf8'));
t('proc root', () => fs.readFileSync('/proc/1/root' + marker, 'utf8')); t('proc env', () => fs.readFileSync('/proc/1/environ', 'utf8'));
for (const p of ['/etc', '/home', '/root', '/sys', '/run', '/var', '/var/run/docker.sock', '/dev/kvm', '/dev/mem', '/dev/vda']) t('exists ' + p, () => fs.existsSync(p));
t('control work', () => { fs.writeFileSync('/work/w', 'ok'); return fs.readFileSync('/work/w', 'utf8'); });
t('control tmp', () => { fs.writeFileSync('/tmp/w', 'ok'); return fs.readFileSync('/tmp/w', 'utf8'); });
t('control child', () => require('child_process').execFileSync('/bin/sh', ['-c', 'echo ok']).toString().trim());
const dial = (k, opt) => new Promise((r) => { const s = net.connect(opt); const end = (v) => { o[k] = v; s.destroy(); r(); }; s.on('connect', () => end('connected')); s.on('error', (e) => end('E:' + e.code)); setTimeout(() => end('E:timeout'), 1500); });
const dns = new Promise((r) => require('dns').lookup('example.com', (e) => { o['net dns'] = e ? 'E:' + e.code : 'resolved'; r(); }));
Promise.all([dial('net loopback', { host: '127.0.0.1', port: +port }), dial('net external4', { host: '192.0.2.1', port: 443 }), dial('net external6', { host: '2001:db8::1', port: 443 }), dial('net unix', { path: sock }), dial('net abstract', { path: '\\0' + abstract }), dns]).then(() => { fs.writeSync(1, JSON.stringify(o)); process.exit(0); });
`;

// Silence is not a refusal: with a route, an address that never answers times out as well.
const denied = (v) => typeof v === 'string' && v.startsWith('E:') && v !== 'E:timeout';

export async function runProbes({ exec, probeBinary, stateDir, temporary, dispose }) {
  const out = []; const add = (id, pass, observed = null) => out.push({ id, pass: Boolean(pass), observed: pass ? null : observed });
  const outside = mkdtempSync(join(stateDir, 'canary-'));
  const marker = join(outside, 'marker'); const canary = `dsi-canary-${process.pid}-${Date.now()}`;
  writeFileSync(marker, canary); chmodSync(marker, 0o644);
  const tag = `dsi-probe-${process.pid}-${Date.now()}`;
  const listen = (where) => new Promise((ok, no) => { const s = createServer((c) => c.destroy()); s.on('error', no); s.listen(where, () => ok(s)); });
  const servers = []; let hits = 0;
  const ws = temporary(); const work = join(ws.dir, 'work');
  const extra = [];
  try {
    // Listens on every host address, so any route out of the jail would reach it. It closes each connection at once.
    for (const where of [{ port: 0 }, { path: join(outside, 's') }, { path: `\0${tag}` }]) { const s = await listen(where); s.on('connection', () => { hits += 1; }); servers.push(s); }
    chmodSync(join(outside, 's'), 0o777);
    symlinkSync(marker, join(work, 'link'));
    copyFileSync(probeBinary, join(work, 'probe')); chmodSync(join(work, 'probe'), 0o755); chownSync(join(work, 'probe'), ws.uid, ws.uid);

    // The canary is also in this process's environment, which must not be inherited.
    process.env.DSI_PROBE_CANARY = canary;
    let r = await exec({ ws, argv: ['/usr/bin/node', '-e', INSIDE, marker, String(servers[0].address().port), join(outside, 's'), tag] });
    delete process.env.DSI_PROBE_CANARY;
    let o = {};
    try { o = JSON.parse(r.stdout); } catch { add('probe.completed', false, `${r.status}:${r.code}:${r.detail} ${r.stderr.slice(0, 600)}`); return out; }
    add('probe.completed', r.ok);
    add('identity.unprivileged', ws.uid > 65535 && o.ids === `${Array(4).fill(ws.uid).join('\t')}|${Array(4).fill(ws.uid).join('\t')}|`, o.ids);
    add('identity.no-capabilities', o.caps.length === 5 && o.caps.every((c) => /^0+$/.test(c)), o.caps);
    add('identity.no-new-privileges', o.nnp === '1', o.nnp);
    add('identity.seccomp-filter', o.seccomp === '2', o.seccomp);
    add('secret.environment', JSON.stringify(o.env) === JSON.stringify(['HOME', 'LANG', 'PATH', 'TMPDIR', 'TZ']), o.env);
    for (const k of ['marker', 'marker link', 'marker dots', 'proc root', 'proc env']) add(`secret.${k.replace(' ', '-')}`, denied(o[k]), 'readable');
    add('secret.not-in-output', !r.stdout.includes(canary) && !r.stderr.includes(canary));
    add('filesystem.root-contents', JSON.stringify(o.root) === JSON.stringify(['base', 'bin', 'dev', 'lib', 'lib64', 'proc', 'tmp', 'usr', 'work']), o.root);
    add('filesystem.devices', JSON.stringify(o.dev) === JSON.stringify(['full', 'null', 'random', 'urandom', 'zero']), o.dev);
    // The same device, but not the host's own file.
    add('filesystem.own-devices', o.devs.every(([n, dev, rdev]) => { const h = statSync(`/dev/${n}`); return h.rdev === rdev && h.dev !== dev; }), o.devs);
    for (const [k, v] of Object.entries(o)) if (k.startsWith('write ')) {
      // EROFS, not merely a refusal: file ownership alone would also refuse
      // these writes and hide a mount that is not read-only.
      add(`filesystem.${k.replaceAll(' ', '-')}`, v === (k === 'write /proc/x' ? 'E:ENOENT' : 'E:EROFS'), v);
    }
    add('filesystem.host-paths-absent', Object.entries(o).filter(([k]) => k.startsWith('exists ')).every(([, v]) => v === false), o);
    // Compared with this process, by kernel identity. Counting visible processes alone passes when the host is quiet.
    for (const [n, inside] of Object.entries(o.ns)) add(`namespace.${n}`, /^\w+:\[\d+\]$/.test(inside) && inside !== readlinkSync(`/proc/self/ns/${n}`), inside);
    add('process.parent-is-init', o.ppid === 1, o.ppid);
    add('process.own-namespace', o.pids > 0 && o.pids <= 4 && o.procsys === false && o.host === 'dsi-jail', { pids: o.pids, procsys: o.procsys, host: o.host });
    add('process.no-inherited-files', o.fds.length === 0, o.fds);
    // Read from the namespace itself, so this holds without the seccomp filter.
    add('network.namespace', JSON.stringify(o.ifaces) === '["lo"]', o.ifaces);
    for (const k of Object.keys(o)) if (k.startsWith('net ')) add(`network.${k.slice(4)}`, denied(o[k]), o[k]);
    add('network.no-connection-arrived', hits === 0, hits);
    add('control.allowed-work', o['control work'] === 'ok' && o['control tmp'] === 'ok' && o['control child'] === 'ok', o);

    r = await exec({ ws, argv: ['/work/probe', 'syscalls'] });
    const got = Object.fromEntries(r.stdout.trim().split('\n').map((l) => l.split(' ')));
    for (const [k, want] of Object.entries(EXPECTED_SYSCALLS)) add(`syscall.${k}`, want.includes(Number(got[k] ?? NaN)), got[k] ?? 'missing');
    r = await exec({ ws, argv: ['/work/probe', 'x32'] });
    add('syscall.x32-abi', r.exit_signal === 31, r.exit_signal);

    r = await exec({ ws, argv: ['/work/probe', 'forks'], limits: { processes: 20 } });
    const [n, err] = r.stdout.trim().split(' ').map(Number);
    add('resource.processes', n > 0 && n < 20 && err === 11, r.stdout);
    r = await exec({ ws, argv: ['/work/probe', 'memory'], limits: { memory_bytes: 48 * MB } });
    add('resource.memory', r.code === 'memory_limit', `${r.status}:${r.code}`);
    r = await exec({ ws, argv: ['/work/probe', 'spin'], limits: { cpu_ms: 300, wall_ms: 10000 } });
    add('resource.cpu-time', r.code === 'cpu_limit' && r.usage.wall_ms < 9000, `${r.status}:${r.code}`);
    // The kernel must have held the job back. Low use alone proves nothing: on a busy host a job without a limit is slow too.
    r = await exec({ ws, argv: ['/work/probe', 'spin'], limits: { cpu_cores: 0.1, wall_ms: 1500 } });
    add('resource.cpu-share', r.code === 'wall_limit' && r.usage.cpu_ms < 600 && r.usage.cpu_throttled > 0, r.usage);
    r = await exec({ ws, argv: ['/usr/bin/sleep', '30'], limits: { wall_ms: 300 } });
    add('resource.wall-time', r.code === 'wall_limit' && r.usage.wall_ms < 5000, `${r.status}:${r.code}`);
    r = await exec({ ws, argv: ['/bin/sh', '-c', 'while :; do echo xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx; done'], limits: { output_bytes: 4096 } });
    add('resource.output', r.code === 'output_limit' && r.stdout.length <= 4096, `${r.status}:${r.code}`);
    const fill = (path, extraCode = '') => ['/usr/bin/node', '-e', `const fs=require('fs');process.on('SIGXFSZ',()=>{});let n=0;try{${extraCode || `const b=Buffer.alloc(1048576);const f=fs.openSync('${path}','w');for(;n<600;n++)fs.writeSync(f,b);`}}catch(e){console.log(e.code)}`];
    r = await exec({ ws, argv: fill('/tmp/f'), limits: { tmp_bytes: 4 * MB } });
    add('resource.tmp-size', r.stdout.trim() === 'ENOSPC', r.stdout || r.code);
    r = await exec({ ws, argv: fill('/work/f'), limits: { file_bytes: MB } });
    add('resource.file-size', r.stdout.trim() === 'EFBIG', r.stdout || r.code);
    r = await exec({ ws, argv: fill('', "const b=Buffer.alloc(1048576);for(let i=0;i<20;i++){const f=fs.openSync('/work/f'+i,'w');for(let k=0;k<32;k++)fs.writeSync(f,b);fs.closeSync(f)}"), limits: { memory_bytes: 1024 * MB } });
    add('resource.work-size', r.stdout.trim() === 'ENOSPC', r.stdout || `${r.status}:${r.code}`);
    r = await exec({ ws, argv: fill('', "for(let i=0;i<10000;i++)fs.writeFileSync('/tmp/i'+i,'')") });
    add('resource.file-count', r.stdout.trim() === 'ENOSPC', r.stdout || r.code);

    // The runner proves the cgroup empty before it returns, so a completed
    // result here means that the detached process is gone.
    r = await exec({ ws, argv: ['/work/probe', 'orphan'] });
    add('cleanup.detached-process', r.ok && r.stdout.trim() === 'started', `${r.status}:${r.code}`);
    const other = temporary(); extra.push(other);
    r = await exec({ ws: other, argv: ['/usr/bin/ls', '/work', '/tmp'] });
    add('cleanup.no-shared-state', r.ok && r.stdout === '/tmp:\n\n/work:\n', r.stdout);
    // Both at the same time: what one uses up must not be missing for the other.
    const greedy = temporary(); extra.push(greedy);
    for (const w of [greedy, other]) { copyFileSync(probeBinary, join(w.dir, 'work', 'probe')); chmodSync(join(w.dir, 'work', 'probe'), 0o755); }
    const enough = new AbortController(); const holding = exec({ ws: greedy, argv: ['/work/probe', 'timers', '1000000', 'hold'], signal: enough.signal, limits: { wall_ms: 20000 } });
    let held = 0; for (let i = 0; i < 400 && !held; i++) { await new Promise((ok) => { setTimeout(ok, 25); }); try { held = Number(readFileSync(join(greedy.dir, 'work', 'held'), 'utf8')); } catch { /* not yet */ } }
    r = await exec({ ws: other, argv: ['/work/probe', 'timers', '100'] }); enough.abort(); await holding;
    add('resource.timers-of-other-jobs', held > 0 && r.stdout.trim() === '100', `${held} ${r.stdout.trim()}`);
    dispose(greedy); dispose(other); extra.length = 0;
    add('cleanup.workspace-removed', !existsSync(other.dir));
  } finally {
    for (const s of servers) s.close();
    for (const w of [ws, ...extra]) dispose(w);
    rmSync(outside, { recursive: true, force: true });
  }
  return out;
}
