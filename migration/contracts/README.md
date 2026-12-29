# Shared contracts for Rust, Python, Go and TypeScript

Part of #108. This directory holds the known answers that every language must reproduce, one small reference client for each language, and the rules for messages between processes. The JSON Schemas stay in [`contracts/schemas`](../../contracts/schemas) and the exit codes in [`contracts/exit-codes.v1.json`](../../contracts/exit-codes.v1.json).

Rust is the reference implementation: [`native/rust/crates/dsi-contracts`](../../native/rust/crates/dsi-contracts).

## What you need

| If you write | Use |
|---|---|
| Rust | The crate `dsi-contracts` |
| Python | [`clients/python/dsi_wire.py`](clients/python/dsi_wire.py), standard library only |
| Go | [`clients/go/wire`](clients/go/wire), standard library only |
| TypeScript | [`clients/typescript/wire.mts`](clients/typescript/wire.mts), Node standard library only |

You may copy a client into your package. Then run the vectors in your own tests, so that your copy cannot drift.

The clients check messages completely. They do not check Task, Evidence, Citation, Permission, Decision and Receipt, because a second set of those rules could differ from the first. Use the Rust crate or the native CLI (#109) for that, or a JSON Schema library together with `vectors/contracts.v1.json`.

## Vectors

| File | Content |
|---|---|
| `documents.v1.json` | JSON text with its canonical form, digest and indented form. `strict` is the code with which a reader must refuse it. `refused` lists bytes that are no JSON |
| `contracts.v1.json` | Samples, changes and the exact list of problems. Decisions with the reason. Paths and scopes |
| `messages.v1.json` | Valid and invalid messages of the process protocol |
| `times.v1.json` | Timestamps in milliseconds since 1970, or null |
| `exact.v1.json` | Text forms of exact amounts |
| `signatures.v1.json` | Signed bytes (DSSE v1) and Ed25519 signatures with a public test key |

The answers come from the JavaScript version at the commit in `oracle`. `messages`, `exact` and the `strict` codes are new rules, so their answers are written by hand in `generate.py`. No answer comes from a native program.

## Values

1. **Digest.** SHA-256 over canonical JSON: UTF-8, names in the order of their UTF-16 code units, no space, numbers as in ECMAScript. Two shortest texts can be equally near to a double. Then the last digit is even, which the vector `fraction-tie` tests. The bytes are those of the JavaScript version, so every stored digest, receipt and signature stays valid.
2. **Reading.** A new document is refused when two languages could read it in different ways: a name twice, an integer beyond 2^53 - 1, a number that loses digits, a lone surrogate, a byte order mark, bytes that are not UTF-8, or more than 64 levels. When a document has two of these faults, which code comes first is not part of the contract.
3. **Old documents.** The JavaScript version accepted some of these. `parse_legacy` in Rust reads them in the old way, only to repeat an old digest. It cannot read a lone surrogate and refuses it. A store that holds one needs its own migration step.
4. **Amounts.** An exact amount is text in the form of [`exact.v1`](../../contracts/schemas/exact.v1.schema.json). Each value has one spelling. An amount is never a JSON number.
5. **Null and missing** are different, also in a digest.
6. **Time** is UTC as `YYYY-MM-DDThh:mm:ssZ`, with three digits for milliseconds or none.

## Process protocol, version 1

A caller starts a program by its absolute path, with an argument array and an environment that it names. It writes one line of JSON to standard input and reads one line from standard output.

- The request is [`process-request.v1`](../../contracts/schemas/process-request.v1.schema.json): `id`, `command`, `revision`, `input`, `input_digest`, `deadline_ms`.
- The response is [`process-response.v1`](../../contracts/schemas/process-response.v1.schema.json): the same `id` and `input_digest`, then `output` with `output_digest`, or `error` with `kind` and `code`.
- A line holds at most 8 MiB. A stream may hold many requests, each with its own `id`. The program answers in order.
- After the deadline, and after every answer, the caller stops the whole process group. This is also how to cancel.
- Standard error is not part of the protocol. Never write raw input, a path or a secret to it.
- An unknown version, field or command, a digest that does not match, a second answer, text after the answer, an exit code other than 0 or no answer is a failure. A failure is never a result.
- A message is never an authorization. The Rust authority (#114) checks every permission itself.

To change a message or a rule incompatibly, add a new version. Do not edit version 1 after a consumer has merged.

## Checks

```
cargo test --locked --manifest-path native/rust/Cargo.toml
python3 migration/contracts/clients/python/client.py verify migration/contracts/vectors
go run -C migration/contracts/clients/go . verify ../../vectors
node migration/contracts/clients/typescript/client.mts verify migration/contracts/vectors
```

Three more checks need built programs or the frozen JavaScript version. `migration/oracle` calls the exported functions of a clean checkout of the `reference` commit of the [inventory](../legacy-inventory.v1.json), and it goes away with the legacy code.

| Check | Purpose |
|---|---|
| `generate.py --legacy DIR --check` | The vectors are still the answers of the frozen version |
| `differential.py --legacy DIR --rust PEER` | Rust and JavaScript agree on more than 15,000 generated values |
| `interop.py --rust PEER --go PEER` | Four languages call each other and agree on caller failures and raw server streams |

`PEER` for Rust is `native/rust/target/release/examples/peer`, built with `cargo build --release --example peer`.

The [conformance report](conformance.md) records the verified revisions, coverage and reproduction commands.

## Differences from the JavaScript version

| Subject | JavaScript | Native |
|---|---|---|
| Reading JSON | `JSON.parse` | The strict reader above for new documents |
| `utcMillis` | Also accepts years with six digits and a sign | Refuses them. No contract ever allowed them |
| Private data directory | Resolves `..` and a link that leads nowhere as text | Refuses them with `state_dir_not_plain` |
| Text of an error of a malformed contract | Names the contract, for example `invalid_task` | Same |
