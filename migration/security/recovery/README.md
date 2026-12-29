# Emergencies, recovery and migration in Rust

Issue [#116](https://github.com/DeFiScoring/model/issues/116), for the requirements of [#31](https://github.com/DeFiScoring/model/issues/31). Status: **provisional, not qualified**. Nobody but the author has drilled it, and all state is synthetic.

Reference: `8ab62fa8d950cec2ebb2eb1e9961e76b23355943`, the head of [#101](https://github.com/DeFiScoring/model/pull/101).

| File | Holds |
|---|---|
| [INCIDENT.md](INCIDENT.md) | Emergency stop, incidents, common failures |
| [RUNBOOK.md](RUNBOOK.md) | Install, first run, backup, restore, update, drills |
| [MIGRATION.md](MIGRATION.md) | The step from the JavaScript version, and the way back |
| `tests.v1.json` | Every legacy test and drill with its native tests |
| `threats.v1.json` | Threat model. A test compares both lists with the code |

## Sources

| JavaScript in `ops/runbooks` | Rust in `native/rust/crates/dsi-recovery` |
|---|---|
| `backup.mjs`, `evidence-store.mjs`, `emergency.mjs` | `src/backup.rs`, `src/files.rs`, `src/evidence.rs`, `src/emergency.rs` |
| `first-run.mjs`, `synthetic.mjs`, `expected.v1.json` | `src/first_run.rs`, `data/expected.v1.json` |
| `dsi-ops.mjs` | `src/command.rs`. `init`, `status`, `revoke`, `resume` and `reset-clock` are in `dsi-authority`, and `isolation` is `dsi-isolation probe` |
| `drills.mjs`, `authority-drills.mjs`, `load-drills.mjs` | `tests/restore.rs`, `tests/operator.rs`, `tests/in_jail.rs` |
| None | `src/migrate.rs` |

## Interface

The program is `dsi-recovery`. Backups keep the format `dsi.backup.v1`, so a backup of the JavaScript version can be restored. Every answer is JSON. This crate reads and writes the authority only through `dsi-authority`.

## Differences

| Subject | JavaScript | Rust |
|---|---|---|
| Drills | A command of the operator program | Tests, so the program has no code that breaks things on purpose |
| Jail of the first run | Has Node | Has a shell, so the digest of the patch receipt is a new one. Answer and denial have the old digests |
| Option that is given twice | The last one counts | Refused |
| Mistake in the options | Always `bad_arguments` | A code that says what is wrong, with the same exit code |
| Errors | JSON on standard output | Kind and code on standard error |

## Times

`cargo run --release -p dsi-recovery --features jail-tests --example recovery_times`, on four shared cores. The JavaScript numbers are from its runbook, with one or two runs each on another machine. They only show the order of size.

| Step | p50 | p95 | Runs | JavaScript |
|---|---|---|---|---|
| Backup, 50 records and 1,000 audit entries | 13 ms | 14 ms | 20 | 4 and 5 ms, with a few records |
| Restore of it | 18 ms | 20 ms | 20 | 23 and 24 ms |
| Migration of its authority | 17 ms | 17 ms | 20 | None |
| Backup, 1,000 records and 50,000 audit entries | 256 ms | 329 ms | 10 | Not measured |
| Restore of it | 355 ms | 375 ms | 10 | 441 and 535 ms |
| Migration of its authority | 511 ms | 555 ms | 10 | None |
| Comparison before going back | 147 ms | 149 ms | 10 | None |
| Stop with one job | 8 ms | 9 ms | 20 | 34 and 35 ms |
| Stop with three jobs | 19 ms | 21 ms | 20 | 51 and 58 ms, under load |
| Stop without an authority | 5 ms | 31 ms | 20 | 31 and 32 ms |
| Sweep of one abandoned job | 8 ms | 9 ms | 20 | 11 and 14 ms |

The largest use of memory was 59 MB. These are not targets.

## Drill of all three languages

Issue [#232](https://github.com/DeFiScoring/model/issues/232). `drill_test.go` in `native/go/internal/orchestration` uses the real programs. Go signs with synthetic keys.

| What happens after the backup | What the drill shows |
|---|---|
| A stop of inference | The copy is stopped before any command can see it, and only a new `inference enable` ends that |
| Two journal entries | The Python check refuses the copy |
| A reservation without a settlement | It is counted, and not given back |
| A task ends that a worker held | The task check refuses the copy. Its lease counts neither before nor after the adoption, and the next token is higher |
| A review is used | Its signature is void, because a restore starts a new epoch |
| An actor is withdrawn | The actor stays withdrawn |
| A halt | The copy is halted until a person signs |

The restore is also killed once while it copies, and then repeated. A signature does not count an hour too early or too late. A second drill restores the newest backup, after refusals of a wrong anchor, a missing anchor and a shortened file. There, a person has to resume and enable, and then work goes on.

On four cores with a 96 MB store, in eight runs of a debug build, the restore took 0.39 to 0.44 s. The loss was four audit entries, two journal entries and one ended task: everything since the backup. These are not targets.

The installed-process drill also exercises a checked restore. It refuses held task leases and unproven metering before moving the authority anchor. The current backup remains halted after publication and records both verifier digests. The Rust failure-injection tests cover interruptions before and after the anchor moves, and the directory lock keeps a retry from removing a live stage. Full disks are in `tests/in_jail.rs` of `dsi-recovery`, and a wrong clock of the authority is in `tests/broker.rs` of `dsi-authority`.

## Not qualified

- **Independent operator.** Nobody else has followed the runbooks on a new machine.
- **Real state.** The migration was tried with one synthetic state that the JavaScript version wrote.
- **Real stores.** The checked restore calls the existing Python and Go verifiers against trusted surviving references. The drill uses synthetic data. Missing current references leave the store unproven. [Checked restore runbook](RUNBOOK.md#checked-restore-of-private-stores-and-tasks)
- **An old task store.** It can be adopted only by a program that calls `AdoptRestored`. No command of `dsi` does.
- **Loss of a machine or of power.** The drills delete files, fill disks and kill processes.
- **Offline installation.**
