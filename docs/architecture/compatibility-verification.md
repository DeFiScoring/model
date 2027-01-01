# Website lock verification

The refresh for [#2](https://github.com/DeFiScoring/model/issues/2) was prepared from model revision `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`. The table compares immutable website revisions. The lock records Git objects and declared statuses for review.

| Evidence | Prior lock | Refresh candidate |
| --- | --- | --- |
| Website commit | `d740b7258cf955ba16dcd1bbd9726634cf62a8a4` | `43438c2c51ea93baa4f95e34c45d653a8e134fe1` |
| Capabilities | 72 provisional | 72 provisional |
| Artifacts verified against Git blobs | 437 | 437 |
| Pending mapped pull requests | 0 | 0 |
| SHA-256 of lock file bytes | `6b65ccd6a3933828f16310bb1df2029ad26126deb980af2850616a5155992e16` | `d6cebfc9b2a5532ea7c3a12ea4fb1a6694b83d95217b855ba54ed373caca0b3b` |
| SHA-256 of matrix file bytes | `38937e9a6c5d19159826c9ccc651707b6fa4f5d7e70c3929d571f58b2f863054` | `05303a69b764e2a16899d301d9ce8ead345f22480689448ca90cbac4dbd14821` |

Drift from the prior lock includes 231 modified tracked paths, with no mapped additions or removals. It touches 63 capabilities and 32 model issue consumers. The three historical website PRs are merged, and the extra mapped website interface remains attached to INT-022 and INT-023. [Website PR #1414](https://github.com/DeFiScoring/website/pull/1414), [#1417](https://github.com/DeFiScoring/website/pull/1417), [#1418](https://github.com/DeFiScoring/website/pull/1418), [website issue #1166](https://github.com/DeFiScoring/website/issues/1166).

On the prior lock, the gate returned `upstream_drift` for `.github/ci-verdict.json` and `review_missing` for the unchanged `.github/workflows/ci.yml` at the new website revision. This refresh makes the new bytes available for review. Licence disposition remains unreviewed and the import review list is empty. The downstream review of changed contract semantics is tracked separately. [Product compatibility audit PR #383](https://github.com/DeFiScoring/model/pull/383).

## Reproduce

With the locked Rust toolchain, build the CLI and run these commands against a bare, read-only website clone containing both cited commits. Run `compat drift` at the model base above to reproduce the pre-refresh comparison. Its exit code is 4 when changes are present.

```sh
cargo build --locked --release --manifest-path native/rust/Cargo.toml --bin dsi
native/rust/target/release/dsi compat drift --rev 43438c2c51ea93baa4f95e34c45d653a8e134fe1 --website ../website.git
```

In the refresh checkout:

```sh
native/rust/target/release/dsi compat verify --website ../website.git
DSI_WEBSITE_REPO=../website.git npm run compat:verify
sha256sum compat/website.lock.json docs/architecture/compatibility-matrix.md
cargo test --locked --manifest-path native/rust/Cargo.toml -p dsi-compat
```

Two native builds produced byte-identical locks and matrices in a disposable checkout. A separate `git cat-file --batch` pass resolved each `commit:path` on both revisions and matched its object type, Git blob ID, byte count and SHA-256 against the lock. The 10 Rust compatibility tests passed. Their synthetic Git fixtures cover missing files, duplicate identifiers, byte changes, unmerged paths, symlinks, approval expiry and path-local drift. The reproduction used Git objects. Website code was neither checked out nor executed.

Revert the refresh commit to restore the previous lock and matrix. Keep [#2](https://github.com/DeFiScoring/model/issues/2) open until a second reviewer reproduces the evidence and reviews the affected interfaces.
