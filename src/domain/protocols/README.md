# Protocol dossiers (#19)

A dossier holds the evidence about one deployment: its contracts, implementations, governance, admin control, oracles, bridges, venues, collateral, incidents and tokenomics.

**Status:** one synthetic dossier, shaped like the Ethereum Aave V3 Core market. Its structure is realistic, but every block, date, value and reference is invented. It contains no address. Do not use it for a statement about the real protocol.

| File | Purpose |
|---|---|
| `dossier.mjs` | Format and checks (`dsi.dossier.v1`) |
| `asof.mjs` | The dossier at one block, as known at one time. Dependencies, shared upstreams and incidents |
| `registry.mjs` | Lookup by exact deployment, the deployment shape for #20 to #24, and invalidation events |
| `synthetic.mjs` | The synthetic dossier |

## Rules

- A claim has a block range (`effective`) and a date when it became known (`known_at`). A question needs both a block and a date.
- Anything learned after that date is not mentioned at all. A change that was known but not yet in force is listed under `scheduled`.
- Claims are not edited. A correction is a new claim that names the old one in `replaces`.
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

A dossier describes one deployment by block. The graph (`dsi.protocol-graph.v1`) connects many, by time: networks, protocols, versions, deployments, contracts, tokens, oracles, governance, bridges, markets, pools, vaults, audits, incidents, corrections and methods.

| File | Purpose |
|---|---|
| `graph.mjs` | Entity kinds, allowed relations and checks |
| `graph-view.mjs` | The graph as of a time, dependencies, audit scope, incident history, name lookup and the entity port for retrieval (#12) |
| `graph-synthetic.mjs` | Two invented protocols on two networks |

- Every relation has a source with its place, an evidence status, an effective time, the date when it became known and a review date. An `unverified` relation is a hypothesis and no part of the graph.
- Two sources of one upstream group count as one.
- An entity depends on its parts and on what its whole depends on, such as the network of its deployment. It does not depend on another deployment of the same protocol.
- `auditScope()` says `covered` only when an audit names the code that runs now. It follows a proxy that points to a proxy, and abstains when a proxy is known but its code is not. That is no statement about safety.
- A shared name returns every entity that has it.
- `conflicts` lists two current values for a relation that can have one. Nothing chooses between them.

A graph of 2,301 relations takes 38 ms to view as of a date, and one of 4,601 takes 81 ms. A dependency query takes under 0.1 ms on both. One run on one machine, synthetic data.

## For #20 to #24

`registry.deployment(key, entity_id, { block, known_at })` returns the implementation, its block range and the dependencies, each with the claim behind it. Only an observation or a calculation can name the implementation. Missing facts are `{ "unknown": "reason" }`. `registry.invalidate()` returns events with `claim_id`, `cause`, `effective_at`, `known_at`, `affected_dossier_ids` and `source_ids`.

## Limitations

- Nothing reads a chain, an explorer or a website. A person or a released record has to supply each fact.
- `upstream_group` is entered by a person. The code cannot discover that two sources copy each other.
- If the source of a correction is withdrawn, the replaced claim does not return by itself. It needs a new claim.
