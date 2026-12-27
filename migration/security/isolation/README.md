# Isolated execution in Rust

Issue [#115](https://github.com/DeFiScoring/model/issues/115), for the requirements of [#14](https://github.com/DeFiScoring/model/issues/14). Status: **provisional, not qualified**. Nobody but the author has reviewed it.

Reference: `8ab62fa8d950cec2ebb2eb1e9961e76b23355943`, the head of [#101](https://github.com/DeFiScoring/model/pull/101).

## Sources

| JavaScript in `src/isolation` | Rust in `native/rust/crates/dsi-isolation` |
|---|---|
| `runner.mjs` | `src/runner.rs`, `src/limits.rs` |
| `host.mjs`, `image.mjs`, `worktree.mjs` | `src/host.rs`, `src/image.rs`, `src/tree.rs` |
| `seccomp.mjs` | `src/seccomp.rs`. A test compares the filter with the reference byte for byte |
| `probes.mjs` | `src/probes.rs`, `src/bin/dsi-probe.rs` |
| `leased-job.mjs` | `src/leased.rs` |
| `native/jail.c`, `native/probe.c` | `native/`, still C |

**The C stays.** The workspace forbids `unsafe`, and a jail needs `fork` and raw system calls. 190 lines of C are easier to review than the same calls behind an exception to that rule. The runner compiles them on the host with `gcc`, and their digest is part of what the probes qualify. `probe.c` is unchanged. `jail.c` has one change: it takes the status channel from its standard input, and the command gets `/dev/null` there.

`tests.v1.json` lists every legacy test with its native tests. `threats.v1.json` is the threat model. A test compares both with the code.

## Tests

| Command in `native/rust` | Needs |
|---|---|
| `cargo test --locked -p dsi-isolation` | Nothing. It tests the refusals |
| `cargo test --locked -p dsi-isolation --features jail-tests` | Root on a disposable x86-64 Linux VM, `gcc` with static libc, cgroup v1 or v2. With v1, no swap |

Without the feature, the tests of the real jail do not exist, so nobody can take them for passed. With it, a host that cannot run them fails.

There are 89 probes, as in the reference. One of them is stricter. The tests remove 25 controls one at a time and check that the right probe fails. Two of these belong to the other version of cgroups on any host.

## Differences

| Subject | JavaScript | Rust |
|---|---|---|
| Program that looks around in the jail | Node | `dsi-probe`. The image holds no Node unless a caller adds it to `programs` |
| CPU share | `cpu_cores`, a decimal number | `cpu_millicores`, a whole number |
| Result and pin | `dsi.sandbox-result.v1`, `linux-jail-v1` | `v2` of both, because of the two rows above |
| Open files in the jail | Any pipe was taken for harmless | Exactly three, and standard input is `/dev/null` |
| Busy workspace, closed worktree | Refused while running | Do not compile |
| Sweep beside a runner that makes or removes a job | Could take it for one that crashed | Every folder names its owner at any moment |
| A cgroup that cannot be read | Counts as empty | An error |
| Output held open after the end | Waited without a limit | Refused after ten seconds |
| Commit in the evidence | The checkout has to be that commit, without changes | Also, the program has to be built from it |
| Variables | `NODE_OPTIONS`, `LD_*` refused | Also `BASH_ENV`, `ENV`, `GLIBC_*`, `GCONV_*` and `PYTHONSTARTUP` |

## Times

`cargo run --release -p dsi-isolation --features jail-tests --example measure`, on four shared cores with cgroup v1:

| What | p50 | p95 |
|---|---|---|
| Workspace, one short command and removal, one at a time | 27 ms | 40 ms |
| The same, 4 at once (106 per second) | 36 ms | 52 ms |
| The same, 8 at once (124 per second) | 63 ms | 82 ms |
| From a cancellation until all 12 processes are gone | 15 ms | 17 ms |
| Beyond a wall limit of 200 ms | 6 ms | 57 ms |

Preparing a runner with all probes takes 3 seconds. The supervisor used at most 25 MB.

## Repeating the qualification

On a machine that you will throw away:

```bash
sudo dsi-isolation probe --runner /var/lib/dsi-runner --disposable-vm "your name" --revision FULL_COMMIT_ID --checkout DIR
```

`DIR` has to be a clean checkout of exactly that commit, and the program has to be built from it. Otherwise nothing runs. The check covers this crate and `Cargo.lock`, not the source of the other DSI crates.

If a project needs one more program, such as an interpreter, add `--program /usr/bin/NAME`, or `--program /usr/bin/NAME=FILE` if it is elsewhere on the host. The image then also holds the libraries that it loads, but no packages. The file and every folder above it must belong to root. This changes the digest of the runner, so use the same options in the same places and register that digest. Untrusted code can use the program too.

It prints every probe with kernel, image and revision, and no host name. That is a self-test and not an independent qualification.

## Not qualified

- **Independent review.** Somebody else has to read the C, the probes and the removed controls, and repeat the run.
- **A named backend.** The owner chooses the image and kernel of the host. A result counts only for that pair.
- **Hostile code.** All jobs share the kernel of the VM.
- **Tools inside.** The image holds a shell, a few programs, and single programs that an operator adds. A project that needs a whole toolchain or its packages cannot run its tests there yet.
- **arm64 and macOS** are refused.
