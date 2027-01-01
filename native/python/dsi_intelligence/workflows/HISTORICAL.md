# Historical workflow cohort admission

The version 2 domain workflow accepts `input.data = "historical"` through an injected `HistoricalCohorts` provider.
A private operator can pass it as the `historical` keyword to `workflows.command.run()` for both run and replay. The
operator also supplies a private store and private output stream. The installed public CLI has no provider and refuses
historical execution and replay.

The provider's `current` callback returns live signed release state, current dataset materials and exclusions, an
independently reviewed use decision, verified chain evidence, and withdrawals. Its authenticator must confirm the
decision's current standing for the named purpose and digest. Use a live clock independent of the replay tape.

## Required pins

`input.sha256` pins the exact input bytes. The `dsi.workflow-cohort-reference.v1` reference pins the compute dataset
manifest, optional context dataset manifest, audience, signed release digest and generation, signed revocation notice
digest and sequence, and the digest of verified chain metadata keyed by admitted evidence ID. Each historical calculation
must name the chain of its evidence. The request names the exact protocol, deployment and version of the admitted
observations. Calculations require a research decision. A trusted internal model port would also
require a distinct retrieval decision for the same evidence. The registered workflow backend serves public inputs.
Private execution through the operator command currently supports computation and replay.

## Execution and replay

Admission is checked before retrieval, before opening the calculator, before each calculator call, before each inference
dispatch through a trusted port, and before returning the report. Replay checks these permissions against live state and
requires the same admission identity recorded on the original report. The recorded clock and model responses are evidence
for reproducibility. Admission compares the release watermark and notice again after reviewing the decisions, so a change
during review cannot publish an admission from the older snapshot.

Expiry, withdrawal, changed evidence or loss of the authority produces a redacted terminal attempt. A later successful
check cannot clear an earlier denial. The attempt retains a request digest, exit reason and receipt. Its question, subject,
cohort bytes, calculations and model responses are removed. A redacted attempt is ineligible for replay. A denied replay
returns a status and reason. Previously stored packages remain subject to the operator's retention and withdrawal process.

Session 04's signed dataset-use operation on PR #403 grants a synthetic aggregate rehearsal permit. This workflow
requires independent historical computation standing and refuses that rehearsal permit. A licensed dataset, its live
source provider and a purpose-specific authority approval are required before a real run.

The publication contract continues to admit its existing synthetic report forms. To disable historical input, remove
the operator's provider. Revert the workflow follow-up to restore the previous replay checks.

See the [verification record](VERIFICATION.md) for the synthetic rehearsal and bounded bundle reads.
