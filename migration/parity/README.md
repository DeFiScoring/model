# Claims

One file for each issue, `ISSUE.json`. Only that issue writes it. `python3 migration/ledger.py` checks all of them.

```json
{
  "schema": "dsi.migration.parity.v1",
  "issue": 109,
  "claims": [
    {
      "state": "ported",
      "legacy": { "src/git/objects.mjs": "BLOB" },
      "native": ["native/rust/crates/dsi-git/src/"],
      "tests": ["native/rust/crates/dsi-git/tests/objects.rs"],
      "review": null
    }
  ],
  "stores": []
}
```

- `python3 migration/ledger.py --open ISSUE` lists what is missing. `--fill ISSUE PATH...` prints the entries for `legacy`.
- `state` is `ported` or `retired`. A retired file needs a `reason`. Tests are ported too, not only sources.
- The blob is the content that you compared. After a later fix in JavaScript the claim is `stale` until you port that fix.
- `differences` lists what behaves differently on purpose. Leave it out when nothing does.
- `review` stays `null` until somebody else has reviewed the port: `{ "url": "https://github.com/DeFiScoring/model/pull/…", "revision": "COMMIT" }`. Never fill it for your own work.
- A store in `stores` has `path` from [`stores.v1.json`](../stores.v1.json), `native`, `tests` and `review`. The tests move a copy and show that withdrawals, used approvals and leases survive.
