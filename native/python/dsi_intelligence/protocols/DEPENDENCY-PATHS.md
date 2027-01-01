# Verified dependency paths

`explain_shared` takes two to eight deployment or entity references, the
effective time, the knowledge cutoff, and an `EvidenceResolver` scoped to
an admitted release. Use exact graph IDs where possible. A name shared by
two deployments produces an explicit abstention.

Graph v2 adds the network-independent `service_provider` entity and the
`relies_on_service` relationship. Pass `schema=GRAPH_V2` when first building
one of these graphs. Existing v1 graphs and their canonical digests are
preserved, and v1 rejects the expanded vocabulary. Both versions use the
same dependency traversal rules and dated evidence checks.

The output includes each subject's shortest fully supported path within
the hop, step and source limits. Each hop carries an exact statement digest,
direction, effective interval, known time, permitted locator, provenance
digest and an independent-origin count. The hop's known time includes the
earliest admissible proof, even if the graph statement was dated earlier.
The verified observation must agree with the subject's chain and any dated
deployment, version or protocol constraints in the graph. Use the same
deployment and protocol IDs in the graph and in admitted observations.
Conflicting active deployment constraints produce an explicit gap.
Disputed relationships, unverified statements and stale observations cannot
support a path. Independently verified statements for disputed hops are
available as redacted `counterevidence`, within the same source budget and
the result limit. A known future upgrade leaves the existing dependency in
force until the upgrade becomes effective.
It revalidates the release and the reported hops before returning. Raw
source identifiers, addresses and citation text stay in the release.
An empty result leaves independence unverified. The packet supports research
explanations of shared dependencies, without a causal or loss estimate.
Publication origins measure independence of the evidence. A shared service
provider still requires a verified dependency path between the graph entities.

The profile consumer can render the deterministic path packet alongside
its specialist answer. The packet requires admitted observations bound to
the statements and their locators. The ordinary workflow still needs that
admission port and a renderer. To roll back, stop requesting these packets
and retain the earlier graph generation for callers that require v1.

## Reproduce

From `native/python` with the locked development dependencies:

```sh
uv run --offline pytest -q tests/protocols
PYTHONPATH=tests uv run --offline python tests/protocols/bench_paths.py --workers 1
PYTHONPATH=tests uv run --offline python tests/protocols/bench_paths.py --workers 2
```

The benchmark uses a frozen synthetic development set with before/after
supplier changes and a stale-evidence negative case. Both arms use the
same graph cutoffs, conflict checks, signed release, source-proof and step
budgets. The BM25 arm permits proof only from its eight highest-ranked
passages. The graph arm proves evidence selected along reachable paths.
Latency includes release and statement verification. Neither arm invokes a
model, so each uses zero model tokens. The test does not measure generated
explanations, answer token budgets or performance on real protocol data.

One cloud run on fixture
`f6c8b1e94f685ac61ae14bc42bd72fdd890c16b67e8fa19d31aab43537b74ede`
used three cases and five repetitions. Both arms had a 16-source proof
budget, a 64-step budget and a six-hop depth limit. The benchmark counts a
hit only when every required hop has a verified proof.

| Arm | Concurrent requests | Supported targets found | Complete-path precision | Complete-path recall | Unsupported targets | Abstentions | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 shortlist | 1 | 1 of 3 | 100% | 33% | 0 | 2 | 3,043 ms |
| Graph traversal | 1 | 3 of 3 | 100% | 100% | 0 | 1 | 3,752 ms |
| BM25 shortlist | 2 | 1 of 3 | 100% | 33% | 0 | 2 | 4,015 ms |
| Graph traversal | 2 | 3 of 3 | 100% | 100% | 0 | 1 | 13,514 ms |

The two-worker run doubles requests for each case against the same
released records and query limits. Targets and abstentions are counted
once per case. The timing samples include every request. Release rechecks
contribute to latency. Cloud load varied between the runs.

A reconciliation with model `main` at `f3f0f17357686b03d8c7d05cbed56c7d9168c20d`
reproduced the same fixture digest, all target counts, and zero unsupported
targets. In that run, graph p95 was 306 ms with one worker and 854 ms with two.
BM25 shortlist p95 was 152 ms and 596 ms. These measurements describe the
synthetic evidence pipeline on the reconciliation runner.
