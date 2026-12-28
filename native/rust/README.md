# Rust workspace

Part of #108. Session 01 owns `Cargo.toml`, `Cargo.lock` and the toolchain. Each crate belongs to the issue in [`contracts/ownership.v1.json`](../../contracts/ownership.v1.json).

`rust-toolchain.toml` pins the compiler. `rustup` installs it at the first command. Run everything from this directory:

```
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
```

After `cargo fetch --locked`, all three also work with `--offline`.

## Add a crate

1. Create `crates/NAME`. The workspace finds it, so you do not edit the root `Cargo.toml`.
2. Take `version`, `edition`, `rust-version`, `publish`, `repository` and `lints` from the workspace, as `crates/dsi-contracts/Cargo.toml` does.
3. Use `dsi-contracts.workspace = true` for canonical JSON, digests, errors, contracts, time, the private data directory and processes.
4. Commit the lines for your own crate in `Cargo.lock`. Cargo writes them. If the file conflicts, take the version of the base branch and run `cargo check` again.
5. For a dependency that is not in `[workspace.dependencies]`, ask in #108. Give the reason, the exact version, the features and the licence. It is added in its own pull request.

## Rules of the workspace

- `unsafe` is forbidden. So are `unwrap`, `expect`, `panic` and floating-point arithmetic outside tests. A crate that needs an approximate number allows it at that function, with the reason.
- Release builds check integer overflow.
- Fail with `DsiError::new(Kind, code)`. The code is safe to log. Never put raw input or a secret in the detail.
- Take the time as a parameter.
