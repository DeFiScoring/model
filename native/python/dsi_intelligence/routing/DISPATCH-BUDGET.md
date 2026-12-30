# Routed dispatch budget

An assistant question has one deadline measured by a monotonic clock. The deterministic lookup, model fallback and independent review share that deadline and the route's aggregate allowance. Historical query time stays in the evidence query. Approval expiry uses the live approval clock and cannot move backward during the run.

Before dispatch, the ladder checks the remaining time and token allowance, checks the current routing decision, and pins the route, family, model identity and artifact digest. An author must leave the required review reserve. When review is mandatory, the author dispatch also rechecks the pinned reviewer's eligibility. The review dispatch checks it again without substituting a reviewer. The gateway runs these checks before calling the provider, after scheduler and authority waits.

Known settlements are charged once. Missing usage consumes the allowance for that attempt. The route withholds drafts after cancellation, overrun or loss of eligibility. Rehearse with synthetic callbacks and the gateway fixture:

```sh
uv run --locked pytest tests/routing/test_dispatch_budget.py tests/assistant/test_routed.py tests/telemetry
```

If eligibility cannot be verified after a rollback, abstain instead of dispatching a reviewer.
