# Offline protocol assurance benchmark

The register compares a reviewed claim with the deployment, implementation,
source revision and compiler settings effective at the requested time and known
by the evidence cutoff. The specialist consumes the typed assurance projection
and its citations. Dependency paths and EIP-1967 observations are supplied by
the existing protocol graph and replay workflows. [Dependency evidence](https://github.com/DeFiScoring/model/pull/364) · [Proxy replay](../../../../migration/domain/monitoring/PROXY-REPLAY.md)

| Synthetic question | Required output |
|---|---|
| Can an audit cover two same-time observations with the same code hash and conflicting source revisions or compiler settings? | Unverified with both conflicting records cited, including when a partial observation separates them |
| What did the earlier research view know before the conflicting revision arrived? | The prior within-scope result remains reproducible at the earlier knowledge cutoff |
| Can a known-chain proxy use implementation evidence from a beacon with a different or missing chain identity? | Unverified, with no attributed implementation code |
| Does same-chain beacon evidence still work? | The complete control cites the deployment and beacon. A later upgrade withholds the earlier review |
| Is a reported finding open, contested or independently reviewed as fixed? | Keep the recorded standing and the applicable review scope. Missing or contested evidence cannot establish safety |

Run from the repository root with the pinned Rust toolchain:

~~~sh
cargo test --manifest-path native/rust/Cargo.toml --locked --offline -p dsi-assurance --all-targets
cargo test --manifest-path native/rust/Cargo.toml --locked --offline -p dsi-domain-tools --test proxy_replay
~~~

For the load comparison, generate 1,000 or 2,000 public synthetic reviews with
the same seed. The report includes accepted and refused records, query time,
peak RSS and a digest over deterministic answers. The graph workload measures
dependency traversal and the evidence projection separately.

~~~sh
cd native/rust
cargo run --release --locked --offline -p dsi-assurance --example assurance_load -- generate 1000 7 |
  cargo run --release --locked --offline -p dsi-assurance --example assurance_load -- run
cargo run --release --locked --offline -p dsi-assurance --example assurance_load -- graph 1000
~~~

## Scripted specialist controls

From native/python with the pinned Python dependencies, use the public test
harness to run the five controls below. The asserted outcomes judge the
specialist workflow around a scripted response. Real model accuracy requires a
separate evaluation with independently admitted data and an approved model.

~~~python
from tests.specialists.profiles.test_profiles import GUARD, Passages, go, mechanism, one, said, task

controls = [
    (mechanism(), {}, "source_statement", "On eip155:1 the guardian of Heron v2 can pause new loans.", "answered"),
    (mechanism(), {}, "source_statement", "The guardian of Heron v2 uses pauseAllMarkets() to pause new loans.", "abstained"),
    (task("anomaly-incident", "incident-timeline", "How does Heron v2 pause new loans?"),
     {}, "chain_state", "On eip155:1 Heron v2 currently has 97 paused markets.", "abstained"),
    (mechanism(), {"deployment": "0x" + "22" * 20}, "source_statement", GUARD, "abstained"),
    (mechanism(), {}, "source_statement", "Heron v2 is safe to use.", "abstained"),
]
for question, metadata, kind, output, expected in controls:
    port = Passages()
    result = go(question, [one(port, **metadata)], port=port, say=[said(kind, output, GUARD)])
    assert result["status"] == expected, (output, result["status"])
~~~

The controls use invented identities and observations. A within-scope audit
result refers to the cited review. It grants no live authority or qualification.
