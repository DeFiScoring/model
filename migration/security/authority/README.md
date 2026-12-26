# Authority: from JavaScript to Rust

Issue #114. Two crates replace `policy/capabilities/` and `src/authority/`:

| Crate | Content |
|---|---|
| `native/rust/crates/dsi-policy` | Pure rules: canonical bytes, contract checks, policy, registered identities, signatures, paths, redaction. No state, no connection, `unsafe` forbidden |
| `native/rust/crates/dsi-authority` | The durable record and every decision. Follows in its own pull request |

The behaviour to keep is that of `8ab62fa8d950cec2ebb2eb1e9961e76b23355943`, the head of pull request 101 with the corrections of the fourth security review. The JavaScript stays in place until a reviewed cutover.

## Sources

| JavaScript | Rust in `dsi-policy/src` |
|---|---|
| `src/lib/canonical.mjs` | `canonical.rs` |
| `src/contracts/index.mjs` for permission, decision and receipt | `contracts.rs`, `time.rs`. An adapter until the shared contract crate (#108) offers the same checks |
| `policy/capabilities/shapes.mjs` | `shapes.rs` |
| `policy/capabilities/policy.mjs`, `policy.v1.json` | `policy.rs`, `data/policy.v1.json`. A test compares the two files byte for byte |
| `policy/capabilities/paths.mjs` | `paths.rs` |
| `policy/capabilities/approval.mjs` | `approval.rs`, `signing.rs` |
| `policy/capabilities/redaction.mjs` | `redaction.rs` |
| `policy/capabilities/untrusted.mjs` | `untrusted.rs` |
| `src/authority/envelope.mjs` | `envelope.rs`, `signing.rs` |
| `src/authority/trust-policy.mjs` | `trust.rs` |
| `src/authority/decision.mjs` | `decision.rs` |
| `src/authority/denials.mjs`, `denials.v1.json` | `denials.rs`, `data/denials.v1.json` |

## Tests

`tests/vectors.rs` compares against known answers in `tests/data/`. They were recorded by running the JavaScript at the revision above. Each file holds the input beside the answer, so a case can be replayed against that revision at any time.

| File | Cases | What has to be equal |
|---|---|---|
| `canonical` | 29 | Canonical text, digest, reviewed text |
| `strings` | 90 | Timestamps, identifiers, relative paths |
| `contracts` | 2,201 | Verdict on permissions, decisions and receipts after edits. The digests of the four schema files are pinned, so a changed schema fails the test |
| `signatures` | 85 | Signature bytes, envelope bytes, public keys, the code of every refused approval and decision |
| `policies` | 50 | Problems of edited capability and trust policies |
| `redaction` | 662 | Redacted text, class and detectors. The test assembles each text, so the file holds nothing that looks like a secret |
| `untrusted` | 37 | Signals, and refusals of proposals |

`tests/rules.rs` ports `test/capabilities/untrusted.test.mjs`, the path tests and the rule tests of `decision` and `denials`, and adds the refusals below.

## Differences on purpose

Each one refuses something that the JavaScript let through. None allows more.

| Input | JavaScript | Rust |
|---|---|---|
| Integer that is not exact in every reader (beyond 2^53 - 1) | Rounded without a word | Refused |
| Duplicate key in a signed statement, a policy or a proposal | Last one wins; the canonical comparison catches it for signed statements only | Refused everywhere |
| Half of a surrogate pair | Accepted | Refused |
| Base64 of a first-format signature with a second spelling | Accepted | Refused |
| Signature with a point of small order, or a key in a second spelling | Refused for envelopes only | Refused everywhere, by the strict check of `ed25519-dalek` |
| Actor who lists the approver as another name of the same person | Compared from the approver's side only | Compared from both sides |
| Unknown field of a registered principal | Ignored | Refused |

## Limits

- Redaction lowers the harm of a leak and is no boundary. See the module text for what passes.
- Only test identities work. `environment` must be `test`, as before.
- The author of the code wrote these tests. #114 asks for an independent security review, and none has happened yet.
