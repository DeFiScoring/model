# Disposable Linux runner

Issue [#14](https://github.com/DeFiScoring/model/issues/14). Status: **provisional, not qualified**. It has automated tests and no independent review.

It runs untrusted commands on a copy of one pinned commit and gives back a screened text diff. It refuses to run when a control is missing.

## Requirements

- Linux x86-64 in a virtual machine that you are willing to throw away
- Root in that machine, `gcc` with static libc, Node 22
- cgroup v1 or v2. With v1, swap must be off

`hostRefusals()` lists what is missing. You attest that the VM is disposable; the code records that as unverified.

## Use

| Call | Result |
|---|---|
| `prepareRunner({ stateDir, disposable })` | Sweeps old jobs, builds the image and jail, runs every probe. Throws if one fails |
| `createWorkspace({ repo, sha })` | Read-only `/base` and a 256 MB writable `/work` from Git objects. Credential files are masked |
| `run(ws, argv, { limits, check })` | Status, exit code, output and usage. No process of the job is left |
| `harvest(ws)` | Changed text files. Refuses links, special files, binaries and too much output |
| `destroy(ws)` | Removes processes, mounts and files |
| `openLeasedWorktree(...)` | The same for an agent: broker grant, lease and fencing token on every step |

A qualification lasts 24 hours, for this boot and these exact files. Each run compares the files again.

## Controls

| Control | Mechanism |
|---|---|
| Network | Own network namespace without a route; IP sockets are refused by seccomp |
| Files | `pivot_root` to a minimal image, read-only except `/work` and `/tmp` |
| Identity | Unprivileged user, no capabilities, `no_new_privs`, own PID and IPC namespaces |
| Memory, processes, CPU | cgroup limits, plus a CPU-time limit |
| Time and output | Supervisor kills the whole cgroup |
| Credentials | Empty environment except five fixed variables; none are mounted |
| Shared objects | Own user and own device files for each job; no `flock`, no file watches; the host's core dump helper is not started |
| Crash | Jobs die with the supervisor; a journal lets the next start remove the rest |

`test/isolation/probes.test.mjs` removes controls one at a time and checks that a probe notices. One test repeats this on a busy host. Until 24 December 2026 a busy host could hide a missing CPU limit: the probe measured slowness instead of the limit.

## Tests

`node --import ./test/support/no-network.mjs --test test/isolation/*.test.mjs`

Without root on a Linux VM, the tests that need the jail are reported as skipped. That is not a pass. Set `DSI_REQUIRE_ISOLATION=1` to make it a failure.

## Not qualified

- **cgroup v2.** All probes and tests passed with v2 on one kind of machine: GitHub's Ubuntu 24.04 runner. The development host has v1. No other v2 host was tried.
- **Kernel exploits.** All jobs share the kernel of the VM. There is no VM per job.
- **Seccomp** is a deny list. A new system call is allowed until someone adds it.
- **Disk throughput** has no limit. Space and file counts do.
- **arm64 and macOS** are refused.
- **Side channels** between jobs that run at the same time. One is simple: a lock with `fcntl` on a file of the shared image. Programs need such locks for their own files, so they are allowed.
- **Host paths:** `/proc/self/mountinfo` shows a job where the runner keeps its files, and the job ID.
- **Code in memory:** a job can run code that it writes to an anonymous file, also when `/work` is read-only. Nothing relies on the opposite.

## Before anyone calls it qualified

Since 26 December 2026 there are 89 probes. Before that, jobs used the host's own device files, a crash could start the host's core dump helper as root, and all jobs shared one user, so one could use up the timers of all others. An independent agent found these.

Evidence so far: all probes (82 at the time) and all tests in `test/isolation`, `test/review` and `test/ops` passed on two kinds of host. They are the development host with cgroup v1 and GitHub's Ubuntu 24.04 runner with cgroup v2 (#53). The author of the runner wrote the probes and started the runs. On the development host, the same tests also passed beside eight busy loops, and a qualification beside four real jobs still found missing CPU, memory and network limits. Still missing:

1. **An independent reviewer** reads the C jail and the probe list, repeats the run and adds probes of their own.
2. **A named backend.** The owner chooses the host image and kernel. A result counts only for that pair.
3. **Kept evidence.** `dsi-ops.mjs isolation --runner DIR --disposable-vm NAME --revision SHA` prints every probe with kernel, runtime, image digest and revision, and no host name. Nobody has decided where it is kept. CI does not keep it.
4. **A protected check.** The job in #53 is not required, and a pull request can change the tests that it runs.
5. **Kernel attacks.** The jail shares the host's kernel. No probe covers a kernel exploit. Hostile code needs a virtual machine that is thrown away.
6. **A separate system user** for the broker, so that a job's host process cannot edit the authority (threat D12).
7. **Failure of the host:** loss of power, a full disk during teardown and a host that runs for weeks were not tried.
