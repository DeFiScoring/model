# Command line

Part of #109. The native `dsi` replaces `src/cli`, `src/git`, `src/compat` and `src/repo`.

## Build and run

```
cd native/rust && cargo build --locked --release --bin dsi
target/release/dsi help
DSI_WEBSITE_REPO=DIR target/release/dsi compat verify
```

It needs Git and no Node. `ownership` and `compat` work anywhere inside a checkout of this repository.

`compat lock` and `compat verify` use the commit in `compat/int-map.v1.json`. They reject `--rev` with `revision_not_supported` before building or writing anything. Use `compat drift --rev COMMIT --website DIR` to compare a different tree. The report records the resolved commit ID. A missing blob returns `drift: object_missing`. Only regular files at exact UTF-8 paths can satisfy lock entries. `compat gate` requires the existing v1 lock and review schemas before interpreting an approval.

## Where each command goes

[`commands.v1.json`](../../native/rust/crates/dsi-cli/commands.v1.json) lists every command of the JavaScript version, its issue and its program. It is part of `dsi`, so the list and the behaviour cannot differ.

| Program | Language | Commands |
|---|---|---|
| `dsi` | Rust | `contract`, `compat`, `ownership`, `serve` |
| `dsi-authority`, `dsi-anomaly` | Rust | `authority` (#114), `anomalies` (#113) |
| `dsi-intelligence` | Python | `intake`, `release` (#117), `research`, `retrieval` (#118), `ask`, `route`, `inference` (#119) |
| `dsi-engineering` | Go | `github`, `index` (#121), `tasks`, `plan` (#122), `repair` (#123) |
| `dsi-exercise` | Go | `engineer`, `operations` (#123). It holds a stand-in for the authority with keys that anyone can derive, so it is a program of its own |

- A command that is not ported ends with exit code 6 and `command_not_ported`. It never starts JavaScript. Use the JavaScript version for it until its issue is done.
- `DSI_AUTHORITY_HOST` names the file that connects `dsi repair` to an authority. `dsi` takes it from the environment of the operator and passes it to `dsi-engineering` only. A request, a task and a repository cannot set it.
- An unknown command ends with exit code 2.
- A native command whose program is not installed ends with exit code 6 and `program_not_installed`.
- To turn a command on, its issue changes `state` to `native` after the comparison below shows no difference, and #109 reviews that.

### Programs in other languages

`dsi` starts `libexec/dsi/PROGRAM serve`, next to its own `bin` directory, and sends one request of the [process protocol](../contracts/README.md):

- command `cli.run`, input [`dsi.cli-call.v1`](../../contracts/schemas/cli-call.v1.schema.json), output [`dsi.cli-result.v1`](../../contracts/schemas/cli-result.v1.schema.json)
- the working directory of the caller, and only `PATH`, `HOME`, `DSI_HOME`, `XDG_STATE_HOME` and `DSI_WEBSITE_REPO` from its environment
- at most one hour and 8 MiB. The texts appear when the command ends

A command with `starts_with` in the list is different. Its program is started directly, with those arguments and then the ones of the person. It gets the same environment and no input. For `dsi-authority serve`, start that program itself, as its own user.

A missing, late or wrong program is a failure. An exit code from a program is no authorization.

`dsi serve` answers `contract.problems` and `canonical.digest` for the other languages.

## Checks

| Command, from the top of the repository | What it shows |
|---|---|
| `cargo test --locked` in `native/rust` | Behaviour and refusals |
| `python3 migration/cli/differential.py --legacy DIR --dsi PROGRAM --website DIR` | Same text, error code and exit code as the JavaScript version, for every connected command. Use an installed `dsi` for the Python and Go commands. `--all` fails when one of their programs is missing |
| `python3 migration/cli/measure.py --legacy DIR --dsi PROGRAM --website DIR` | Time and memory |

`--legacy` is a clean checkout of the `reference` commit of the [inventory](../legacy-inventory.v1.json) after `npm ci`.

## Differences on purpose

| Subject | JavaScript | Native |
|---|---|---|
| `index build`, `index update` | A digest over the index | Another digest, because the index names the program that made it. The counts are the same |
| `retrieval` | Its measured milliseconds | Other times. Every score is the same |
| `anomalies bench` | Speed, memory and the size of a snapshot | The two versions name and measure them in their own way. The counts and the digest of all verdicts are the same |
| `operations evaluate` | Its measured milliseconds and memory | Other values. The digest of all outcomes is the same with six random workflows. With twenty it is left out: before a rollback, Go waits up to 150 simulated seconds for a late request, which the old version did not and so could leave a branch behind ([PR 203](https://github.com/DeFiScoring/model/pull/203)). With `--authority test` it is left out too, because the old version makes new keys for each run and so never repeats its own digest |
| `engineer prepare` | The dossier names the digest of the index | Another digest of the index and so of the dossier. Every other line is the same |
| `engineer evaluate` | A digest of all outcomes, which covers the digest of the index | Another digest, and two more measured values. The counts are the same, and a Go test compares every other field of the 72 workflows |
| Help | Lists the commands | Adds which ones are not ported, `serve`, and `tasks restored`, which only the native version has |
| Text after the code of an error | Text of Node | Own text. Kind, code and exit code are the same in the comparison |
| JSON files | A name twice: the last one counts | Refused, see [the rules](../contracts/README.md) |
| Revision option on lock and verify | `--rev` is ignored | `--rev` is refused because the map already pins a revision |
| Repository | The one that holds the program | The one that holds the working directory |

## Rollback

Use `node src/cli/dsi.mjs`. Both versions read the same files and write the same bytes, so nothing has to be converted.
