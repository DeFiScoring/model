# Independent verification in Rust

Issue [#115](https://github.com/DeFiScoring/model/issues/115), for the requirements of [#18](https://github.com/DeFiScoring/model/issues/18). Status: **provisional, not qualified**. Nobody but the author has reviewed it, and all identities are synthetic.

Reference: `8ab62fa8d950cec2ebb2eb1e9961e76b23355943`, the head of [#101](https://github.com/DeFiScoring/model/pull/101).

## Sources

| JavaScript in `src/review` | Rust in `native/rust/crates/dsi-review/src` |
|---|---|
| `candidate.mjs`, `checks.mjs` | `candidate.rs`, `checks.rs`, `pattern.rs` |
| `verify.mjs`, `receipt.mjs`, `evidence.mjs` | The same names |
| `bundle.mjs`, `submit.mjs`, `mock-github.mjs` | `bundle.rs`, `submit.rs` |
| `directKeys`, `submissionRequest`, `submitBundle` of `src/authority/adapters.mjs` | `office.rs`, `submit.rs` |

`tests.v1.json` lists every legacy test with its native tests, or says why it is not needed. `threats.v1.json` is the threat model. A test compares both with the code.

## How it works

1. A verifier gets a patch, its own plan of cases, and a session with the duty to verify.
2. The static checks run first. If one fails, no code of the patch runs.
3. Each case runs once on the base and at least twice on the patch, in the jail, with `/work` read-only.
4. Two signed reviews are checked: one for the code and one for security.
5. The verifier signs a receipt. It approves nothing.
6. A draft needs a person's approval for exactly its digest. Only a mock in memory can receive it.

## For other programs

`dsi-review serve` answers in the shared process protocol, see `migration/contracts/README.md`.

| Process | Commands | Has |
|---|---|---|
| `serve bundle` | `bundle` | The authority and the trust policy. No key, no plan and no jail |
| `serve verify` | `verify`, `bundle` | Also the key, the plan, the repository and the jail. Needs root on a disposable VM |

```bash
sudo dsi-review serve verify --state DIR --anchor DIR --policy FILE --tools FILE --key FILE --verifier NAME --plan FILE --repo DIR --runner DIR --disposable-vm NAME
```

- **Host:** names every file and folder. A message cannot. Start one process for each plan and repository, as another user than the agents.
- **Key and plan:** regular files that only their owner can read (`chmod 600`), and no links. The key is Ed25519 in PKCS #8 PEM and has to be registered for `--verifier`.
- **Programs:** if a case needs one more program, start with `--program /usr/bin/NAME` or `--program /usr/bin/NAME=FILE`. Give `dsi-isolation probe` the same options, because they change the digest below.
- **Tools:** `{ "sandbox-runner": { "version": "2", "digest": DIGEST } }`. `DIGEST` is `qualification.runner_digest` of `dsi-isolation probe`. It changes with each start of the host, so register it again.

| Command | Input | Output |
|---|---|---|
| `verify` | `session`, `purpose`, `task`, `candidate` (`dsi.candidate.v1`), `author` (`id`, `role`, `kind`), `reviews` | `envelope`, `result`, `candidate_digest`, `verdict_digest`, `findings` by check, `risks` |
| `bundle` | `task`, `candidate`, `envelope`, `risks`, `title`, `rationale`, `reproduction`, `rollback`, `repo`, `base_branch` | `content`, `digest`, `blockers`, `ready` |

All fields are needed, and no other one is accepted. `session` comes from `session.open` of `dsi-authority`, signed by the verifier. `reviews` maps `review.code` and `review.security` to signed decisions, and may be empty. Then the result is `incomplete`.

An answer without an error is no pass: read `result`, and `ready` of the draft. A draft still needs a person's approval for exactly its digest. The service has no command to submit.

## Tests

| Command in `native/rust` | Needs |
|---|---|
| `cargo test --locked -p dsi-review` | Nothing. A stub stands in for the jail |
| `cargo test --locked -p dsi-isolation -p dsi-review --features dsi-isolation/jail-tests,dsi-review/jail-tests` | Root on a disposable VM, see [the runner](../isolation/README.md) |

`tests/data/checks.v1.json` holds the answers of the JavaScript version for 1,908 synthetic texts and 59 paths. The Rust checks give the same ones.

## Differences

| Subject | JavaScript | Rust |
|---|---|---|
| Names, identities and keys | The caller passes lists and a function | Only the trust policy. A caller cannot bring its own |
| Key of the verifier | Checked when somebody reads the receipt | Checked before the work starts |
| Several valid keys of one signer | Only the first counts | Each one counts, so a key can be replaced without a gap |
| Verifier or author under a second name | The draft compares names, the submission identities if it gets them | Identities everywhere |
| Second verifier who also reviews | Found when the same key is used | Found by identity |
| Withdrawal of a second name of a person | Found if the broker knows that name | Found by the trust policy |
| Patterns | One regular expression engine with backtracking | Linear time |
| Risk that a receipt names, without a valid receipt | One more blocker | The first blocker only |
| Runtime in a receipt | The version of Node | The version of this crate |

## Times

`cargo run --release -p dsi-review --features jail-tests --example review_times`, on four shared cores:

| One verification | p50 | p95 |
|---|---|---|
| One changed file, six real runs | 168 ms | 197 ms |
| Five changed files, six real runs | 162 ms | 192 ms |
| The same without the runs | 36 ms | 40 ms |

The JavaScript version took 1.1 seconds (median of five). Its cases start Node, so most of that is not the verifier. The verifier used at most 13 MB.

## Not qualified

- **Independent review.** Somebody else has to read the checks and repeat a verdict from a clean checkout.
- **Real identities.** There are no registered people yet, so even complete evidence says that it is not qualified.
- **GitHub.** Nothing here can reach it.
- **Known patterns.** The static checks find what they know. A person still has to read the patch.
- **Test runners.** The image of the jail holds a shell and a few programs, so a plan cannot run the tests of a project yet.
