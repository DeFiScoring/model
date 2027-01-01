# Protocol dossiers and graph (#19)

A dossier holds the evidence about one deployment: its contracts, implementations, governance, admin control, oracles, bridges, venues, collateral, incidents and tokenomics.

**Status:** one synthetic dossier, shaped like the Ethereum Aave V3 Core market. Its structure is realistic, but every block, date, value and reference is invented. It contains no address. Do not use it for a statement about the real protocol.

This package has no command and no store. A dossier or a graph is a JSON value that the caller keeps.

| File | Purpose |
|---|---|
| `dossier.py` | Format and checks (`dsi.dossier.v1`) |
| `origins.py` | Which sources are one origin. Copies with the same bytes count once. A copy with other bytes counts as its own origin unless its lineage or group says otherwise |
| `asof.py` | The dossier at one block, as known at one time. Dependencies, shared upstreams and incidents |
| `registry.py` | Lookup by exact deployment, the deployment shape for #20 to #24, and invalidation events |
| `synthetic.py` | The synthetic dossier |

## Rules

- A claim has a block range (`effective`) and a date when it became known (`known_at`). A question needs both a block and a date.
- Anything learned after that date is not mentioned at all. A change that was known but not yet in force is listed under `scheduled`.
- Claims are immutable. A correction names an older claim in the same subject and predicate slot in `replaces`.
- A successor that changes the value at a later effective block takes over at that block. An explicit withdrawal takes effect when it becomes known.
- Independent support counts upstream groups, not sources. A mirror adds nothing. A conclusion counts as many groups as its weakest premise. Claims in a circle are dropped, with everything derived from them. This also applies to one that has a source of its own: record what the source says as a separate claim without premises. While such a claim names an implementation, the lookup abstains.
- A conclusion is also only as good as its weakest premise (`weakest_class`). A calculation on a hypothesis stays a hypothesis.
- Two current claims for one fact are both kept as a conflict. The deployment lookup then abstains.
- A conclusion ends when a premise ends, for example at an upgrade, or passes its review date.
- A hypothesis and a claim without evidence are listed under `hypothetical_edges`. They are no part of the graph, and the lookup never gives one as an implementation.
- A name is not an identity. Only an entity ID selects a contract.
- An address needs a named source, or a reason why it is unknown. It is shown only while that source is known and not withdrawn.
- An incident says nothing about current exposure. That needs its own current evidence.
- `support` can only be `research_only` or `unsupported`. Approving a deployment is a human decision outside this module.

## The graph

A dossier describes one deployment by block. The graph (`dsi.protocol-graph.v1`) connects many, by time: networks, protocols, versions, deployments, contracts, tokens, oracles, governance, bridges, markets, pools, vaults, audits, incidents, corrections, methods and governance decisions: 18 kinds.

| File | Purpose |
|---|---|
| `graph.py` | Entity kinds, allowed relations and checks |
| `graph_view.py` | The graph as of a time, dependencies, audit scope, incident history, name lookup and the entity port for retrieval (#12) |
| `graph_build.py` | Builds a graph from released records and checks every quote |
| `graph_synthetic.py` | Two invented protocols on two networks |

- Every relation has a source with its place, an evidence status, an effective time, the date when it became known and a review date. An `unverified` relation is a hypothesis and no part of the graph.
- Two sources of one upstream group count as one origin. So do two sources with the same bytes, whatever group was written down, and all that such a copy connects. A withdrawn source takes its copies along.
- `support_for()` says `corroborated` only for two origins, and counts several relations that say the same once.
- `timeline_of()` lists every value of one slot over time, such as the code behind a proxy, as it was known on a date. `shared_dependencies()` lists what several entities have in common, such as a bridge or an oracle.
- `build_graph()` takes relations that a person wrote down, each with a quote. The quote has to be in the released record, an address too, and a record that was rejected or replaced is no evidence. What an earlier graph said is carried over unchanged. `weakened` lists carried relations whose source is gone or was replaced, and a person then adds a correction. With one problem there is no graph. It checks that the words are there, and not that they mean the relation.
- An entity depends on its parts and on what its whole depends on, such as the network of its deployment. It does not depend on another deployment of the same protocol.
- `audit_scope()` says `covered` only when an audit names the code that runs now. It follows a proxy that points to a proxy, and abstains when a proxy is known but its code is not. That is no statement about safety.
- A shared name returns every entity that has it.
- `conflicts` lists two current values for a relation that can have one. Nothing chooses between them.
- A replacement stays in the same subject and predicate slot. A dated successor with a different target takes over when it becomes effective.

A graph of 2,305 relations takes 106 ms to view as of a date, and one of 4,609 takes 202 ms. A dependency query takes 0.11 ms and 0.14 ms. Median of five on one machine, synthetic data.

## For #20 to #24

`registry.deployment(key, entity_id, block=, known_at=)` returns the implementation, its block range and the dependencies, each with the claim behind it. Only an observation or a calculation can name the implementation. Missing facts are `{"unknown": "reason"}`. `registry.invalidate()` returns events with `claim_id`, `cause`, `effective_at`, `known_at`, `affected_dossier_ids` and `source_ids`.

## Rollback

`build_graph()` never changes the old graph. Keep it, and read it again to go back:

```python
as_of_graph(previous_graph, at=at, known_at=known_at)
```

To take back one wrong relation, build the next graph with a relation that has `"replaces": "the-wrong-id"` and `"withdraws": True`. A question about an earlier `known_at` still shows what was believed then.

## Limitations

- Nothing reads a chain, an explorer or a website. A person or a released record has to supply each fact.
- `build_graph()` takes the upstream group from the recorded ancestors. A reworded copy whose origin nobody recorded still counts as a second origin.
- No real protocol is in the graph yet. That needs released records with source rights.
- If the source of a correction is withdrawn, the replaced claim does not return by itself. It needs a new claim.

## Replay-bound specialist evidence

Use `EvidenceResolver` when a task needs verified source independence, exact
deployment identity or finality. It snapshots an authorized signed release
directly from the store for a named purpose and audience, and checks its state
again before use. The operator supplies read-only ports
for admitted observations, a dated chain replay and a provider identity
register. The ports are trust boundaries and must come from the evaluation's
admitted inputs. The provider register must preserve known common ancestry as
source rights and release visibility change. The task file supplies none of
those facts.

The resolver checks the exact released citation and bytes, known time,
observation age, version and deployment, and the canonical block and finality
at the requested cutoff. An unclassified upstream contributes no independent
origin. Reworded mirrors with one provider stay together, as do exact copies
and records connected by lineage. A relation uses an admitted statement digest
and its exact UTF-16 locator. A late claim cannot support an earlier query.
Replay must place knowledge at or after the block's effective time and provide
a distinct parent for a non-genesis block.

`protocols.profile_evidence.run_verified_specialist` adapts the verified
metadata to the established specialist packet. It refreshes provenance before
model dispatch and again before returning the result. The ordinary workflow
entry point still requires the caller to wire this resolver to its admitted
cohort and replay stores. This package contains no live chain or source port.
Without those inputs, stop the verified route. Rolling back removes the
opt-in adapter and leaves such evidence unresolved.
