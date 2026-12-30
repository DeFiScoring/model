# Shadow availability for the finality specialist

Shadow mode is an opt-in input for a public synthetic `cross-chain-reasoning` task in the `finality-state` family. The host checks a deterministic Rust replay and supplies its expected canonical digest, the monitored subject and the exact task to `admit_shadow`. The observation's chain and decision timestamp must match the task. This path grants no production read, qualification or alert permission.

Call `run_specialist` with `shadow=admitted` to attach the observation. The specialist retains the established tool receipts. A covered observation with corroborating chain progress leaves the ordinary answer path in place. Missing evidence, a report of block removal, uncertainty about progress, or disagreement between monitor and classifier stops model claims for that task. The result names the reason, links the evidence and asks for human review. The specialist's receipt binds the replay digest. A signed review of a result preserves the shadow observation.

The scoped report includes event, collection and first-known timestamps, record digests, learned upstream groups and the records needed to resolve missing evidence. A reported removal stays unverified until there is an independently verified hash-linked replay. Corroborated reports and correlated outage symptoms do not authorize a finality or financial claim. With the optional argument omitted, the previous specialist output and receipt shape are preserved.

Run the Python tests from `native/python`:

```bash
uv run --locked pytest tests/specialists/profiles/test_shadow_monitor.py
```

Run the installed Rust verification after building `cargo build --locked -p dsi-anomaly --example availability_shadow` from `native/rust`. From `native/python`:

```bash
export DSI_AVAILABILITY_SHADOW_PROGRAM="$(cd ../rust && pwd)/target/debug/examples/availability_shadow"
export DSI_AVAILABILITY_SHADOW_SHA256="$(sha256sum "$DSI_AVAILABILITY_SHADOW_PROGRAM" | cut -d ' ' -f1)"
uv run --locked pytest tests/specialists/profiles/shadow_runtime.py
```

The explicit test fails if the program is missing or its bytes differ. It replays public synthetic traces through the Rust monitor and the specialist's scripted model, including restart with reversed arrival order. The existing #270 Rust-tool scenarios still run through the separate native integration job.
