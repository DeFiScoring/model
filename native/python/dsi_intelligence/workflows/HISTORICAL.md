# Historical workflow cohort admission

The version 2 domain workflow accepts `input.data = "historical"` through an injected `HistoricalCohorts` provider.
Configure the provider in the private operator process. Its `current` callback returns live signed release state, current
dataset materials and exclusions, an independently reviewed use decision, verified chain evidence, and withdrawals.
Its authenticator must validate the signed dataset use decision for the named purpose and digest. Supply a live clock
independent of the replay tape. The public CLI has no historical provider and refuses historical input.

Pin the exact input bytes with `input.sha256`. The `input.reference` schema is `dsi.workflow-cohort-reference.v1`. Its
fields pin the compute dataset manifest and optional retrieval dataset manifest, audience, signed release digest and
generation, signed revocation notice digest and sequence, and the digest of the verified chain metadata keyed by admitted evidence ID. Calculations require a research use decision. Sending
cohort data as model context also requires a retrieval use decision for the identical evidence.

Keep successful bundles under private operator storage. Source and dataset standing is checked before use and return,
including for replay. A denied or withdrawn cohort yields a redacted terminal result. The public publication contract
continues to admit synthetic workflows only. To disable historical input, remove the operator's provider.
