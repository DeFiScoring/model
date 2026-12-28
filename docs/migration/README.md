# From JavaScript to native programs

How to install the native version, move private data, go back, and remove JavaScript. Part of #110. The [decision](../architecture/language-migration.md) says why.

**State today:** every command and every store has a native version. Six JavaScript files have none, and no part has an independent review. `python3 migration/ledger.py` shows this for each issue, and [the register](register.md) lists every file that is left. Nobody has approved a cutover.

## Install

You need Git, Python 3.12 or later, uv, and the versions of Rust and Go that `native/rust/rust-toolchain.toml` and `native/go/go.mod` name. Node is not needed.

```
python3 migration/install.py install --prefix DIR
DIR/bin/dsi help
python3 migration/install.py verify --prefix DIR
python3 migration/install.py health --prefix DIR
```

- It builds from a clean checkout with locked dependencies. Each commit gets its own directory in `DIR/releases`.
- The manifest there lists every file with its digest, and the parts that this checkout does not have yet.
- `health` verifies the files, starts every installed program, and asks one question each in Go and Python through `dsi`. It ends with 1 and names what does not work: a changed file, a missing part, or a program that crashes or takes more than 20 seconds. It sees no private data and no authority. For those, use `dsi-authority status` and `dsi inference status`.
- The switch to the new version is one step. When a build fails, the old version stays active.

## Go back to the version before

```
python3 migration/install.py rollback --prefix DIR
```

It refuses a version whose files are damaged.

## Move private data

Do this once for each issue whose store is ported. [`stores.v1.json`](../../migration/stores.v1.json) lists all of them, each with its only writer.

1. Stop every `dsi` program.
2. Copy the private directory and the anchor directory, and check both copies:

   ```
   python3 migration/state.py copy "$DSI_HOME" COPY
   python3 migration/state.py copy "$DSI_ANCHOR_DIR" ANCHOR_COPY
   python3 migration/state.py verify COPY
   ```
3. Point `DSI_HOME` and `DSI_ANCHOR_DIR` to the copies, and run the native version there.
4. Check what the issue names, at least withdrawals, used approvals, leases and the audit chain.

The JavaScript version keeps the original. **Never let both versions write to the same directory.**

To go back, point both variables to the originals again. What the native version wrote in the meantime is then missing. An approval that was used meanwhile counts as unused in the original, so withdraw such approvals before you go back.

## Remove JavaScript

Only a person decides this. All of these come first:

- [ ] `python3 migration/ledger.py --complete --evidence FILE` passes: every file, command and store is ported or retired, and someone other than the author has reviewed it. [Which reviews count](../../migration/parity/README.md#reviews).
- [ ] Every open pull request with JavaScript is merged and ported, or closed.
- [ ] An administrator has made all checks required on `main` that `REQUIRED` in `migration/cutover.py` names. The old `Check` ran every test. Now each language has its own check, so one that is not required protects nothing.
- [ ] An independent person has repeated the installation, the move of the data and the way back.
- [ ] The owner has approved the cutover in writing on #110.

This names what is still missing. It cannot see the approval of a person:

```
python3 migration/cutover.py ready --repo DeFiScoring/model
```

Then, in one pull request without any other change:

1. Run `python3 migration/cutover.py apply --repo DeFiScoring/model`. It refuses while something is missing. It removes every JavaScript file, `package.json`, `package-lock.json`, `.npmrc`, `.nvmrc` and `eslint.config.mjs`. In `ci.yml` it replaces `Check`, `Isolation` and `Website lock` with the jobs in [`migration/cutover.yml`](../../migration/cutover.yml), which have the same names and need no Node. It commits nothing.
2. Rewrite `AGENTS.md`, `README.md` and the other documents that it names.
3. `python3 migration/check_legacy.py --cutover` passes.

The comparisons with JavaScript go on. They use a separate checkout of the last JavaScript version, and need Node only in CI.

`native/typescript` keeps its own package files. It is optional, and nothing else needs it.

**Rehearse it.** This makes the same change in a temporary copy, runs `dsi` with only Git beside it, and restores everything:

```
python3 migration/rehearse.py --dsi DIR/bin/dsi
```

This rehearses only the steps. [`migration/stack/removal.py`](../../migration/stack/README.md#without-javascript) runs every check without the removed files, and names the workflows that still need one.

**Way back:** revert that one pull request. The last commit with JavaScript stays in the history, and no archive of it is kept on `main`.
