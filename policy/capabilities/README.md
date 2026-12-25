# Trust boundaries and capability broker

Issue [#3](https://github.com/DeFiScoring/model/issues/3). Status: **provisional, not qualified**. It has automated tests and no independent review.

Every session gets an explicit limit before it may use a tool. A prompt is never an authorization boundary: documents, code, logs, MCP results and model output are data.

## Trust zones

| Zone | Contents | Trust |
|---|---|---|
| Z0 host | Broker, authority store, anchor | Trusted. Agents must not run as this user. |
| Z1 sources | Pinned repositories, research exports, fixtures | Content is untrusted |
| Z2 stores | Knowledge releases, task ledger, findings | Internal; content is still data |
| Z3 model | Local inference | Output is untrusted |
| Z4 runner | Leased worktrees, untrusted patches and tests | Hostile |
| Z5 verifier | Fresh checkouts, receipts | Separate actor from Z4 |
| Z6 human | Handoff bundles, approval keys | The only source of approvals |
| external | GitHub, hosted models | Every destination is disabled in policy version 1 |

The blind evaluation store has no zone here because no role may reach it.

## How a call is decided

1. The host authenticates an actor and calls `openSession`. It keeps the returned token; the model never sees it.
2. A model may only propose `{ operation, paths, host }` (`parseProposal`). Extra fields refuse the proposal.
3. `authorize({ permission, session, lease, approval })` takes a shared `dsi.permission.v1` and checks the session, role, operation, tool digest, paths, data class, destination, lease, budget and approval, in that order. It returns `allow` with a grant, or `deny` with a code. Both carry an audit ID and a `dsi.decision.v1` record.
4. The code that does the work calls `redeem(grant_id, request)` just before acting. The request must match what was allowed. A grant works once.
5. Long work polls `check(grant_id)` and stops when it is refused.
6. `settle(grant_id, actual)` records usage.

Any error in the authority store is a denial.

A path in a permission is `<workspace>/<path>`. `<workspace>/` means the whole workspace. `host` is the name of a destination in the policy, never a hostname.

An approval is a `dsi.decision.v1` of kind `human-approval`, signed with its epoch (`signDecision`). Its subject is `requestBinding(permission)`: every field except `id`, `approval_digest` and the two times. The permission then names the approval by digest.

## Revocation

| Action | Effect on the next call |
|---|---|
| `halt` | Everything stops. All sessions, grants and leases end. Approvals signed before it are void. |
| `revoke` actor, tool digest or approval | Refused everywhere, including running work. Permanent. |
| `revokeSession` | That session, its grants and its leases end |
| `resume` | Needs a human signature over the current epoch. Nothing old returns. |

`halt` needs no approval and works with a wrong clock. It is announced in a file next to the anchor first. From that moment every process refuses everything, also while the halt still waits for a lock. If a stop dies halfway, `stopping` in the status is true and everything stays refused until `halt` is repeated. Withdrawing rights and recording what happened still work.

## Size and speed

`node test/capabilities/fixtures/scale.mjs` measures at 100, 1,000, 10,000 and 100,000 audit entries. One run on a small cloud VM, one process that asks and one that writes:

| Entries | `authorize` p50 / p95 | Authorize, redeem and check, per second | Full audit check, p50 | Another writer, p95, alone / during audit checks |
|---|---|---|---|---|
| 100 | 2.3 / 3.0 ms | 210 | 2.0 ms | 3.8 / 4.3 ms |
| 1,000 | 2.2 / 3.2 ms | 205 | 2.0 ms | 3.2 / 4.2 ms |
| 10,000 | 2.1 / 3.1 ms | 216 | 19.2 ms | 3.4 / 7.3 ms |
| 100,000 | 2.0 / 2.7 ms | 228 | 175 ms | 3.1 / 11.1 ms |

The last column includes the time spent waiting for the lock. Before the check read in batches, that value at 100,000 entries was 233 ms in an earlier run. With four writers that never pause, a halt took up to 5.8 s to become durable. Now the refusal starts within 1 ms.

## Files

| File | Purpose |
|---|---|
| `policy.v1.json` | Roles, tools, workspaces, destinations, limits |
| `policy.mjs` | Validation, plus the limits a policy edit cannot change |
| `broker.mjs` | Decisions, grants, budgets, leases, revocation |
| `authority.mjs` | Durable state, anchor, audit chain, recovery |
| `approval.mjs` | Human signatures |
| `paths.mjs`, `redaction.mjs`, `untrusted.mjs` | Input handling |
| `vectors.v1.json` | Decision table with synthetic requests |
| `threats.v1.json` | Threats, controls, tests and what remains open |

Run the tests with `node --import ./test/support/no-network.mjs --test test/capabilities/*.test.mjs`.

## Relation to the website contracts

Read at `a76ae67c`. The class and disposition names follow `intel-redaction/2`. Lease and approval rules follow the same intent as `intel.pr-submission.v1`. No code is copied: those modules are provisional upstream.

Two properties of the upstream modules matter if they are reused here:

- `sealVerification` in `github/submit.mjs` is an unkeyed hash. It detects damage, but anyone can recompute it, so it does not show who verified.
- `submitPullRequest` takes the set of used approvals from its caller. An in-memory set forgets them on restart. Here they are durable.

## Roles

`pr-submitter` is the only role that may submit. `documentation-evidence-editor` writes the handoff and cannot submit. The broker signs its own records as `capability-broker`. A session that read internal data cannot submit, so submission needs a fresh session.

The broker signs its records as a tool with the role `security-reviewer`, because the shared list has no broker role.

## Decisions for the owner

- Accept or change the role limits in `policy.v1.json`.
- Choose how actors authenticate (D13) and which user runs the authority (D12).
- Choose where the anchor is kept. It must not be in the same backup as the authority store.
