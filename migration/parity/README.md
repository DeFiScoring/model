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
- `review` stays `null` until somebody else has reviewed the port, see below. Never fill it for your own work.
- A store in `stores` has `path` from [`stores.v1.json`](../stores.v1.json), `native`, `tests` and `review`. The tests move a copy and show that withdrawals, used approvals and leases survive.

## Reviews

[`reviews.py`](../reviews.py) decides which reviews count. The record alone never does.

1. The reviewer checks out a commit and runs `python3 migration/reviews.py lines ISSUE`. It prints one line for each claim and store, with a digest of all that it covers: the legacy blobs, every native file and test, the differences and the reason.
2. The reviewer approves a pull request on GitHub at exactly that commit. The text of the approval contains the lines of the claims that they reviewed. `dsi-review repeat …` instead of `approve` says only that they ran the tests again. It never counts as a review.
3. Someone records it in the claim. The digest is the one of the line:

   ```json
   "review": { "url": "https://github.com/DeFiScoring/model/pull/N#pullrequestreview-ID", "revision": "COMMIT", "scope": "sha256:…" }
   ```
4. `python3 migration/reviews.py fetch --repo DeFiScoring/model --out FILE` asks GitHub, and `python3 migration/ledger.py --complete --evidence FILE` uses the answer. Keep `FILE` outside Git.

| State | Meaning |
|---|---|
| `missing` | No review is recorded |
| `malformed` | The record has another form |
| `stale` | A covered file, a test or the claim changed after the review. An unrelated change does not matter |
| `unverified` | No answer of GitHub that is at most 24 hours old, or the reviewed commit is not in this checkout |
| `refused` | GitHub does not support it: no approval, dismissed or taken back, another commit or digest, a bot, no right to review, or a person who opened the pull request or wrote one of the files |
| `verified` | All of this holds |

`python3 migration/reviews.py report --evidence FILE` lists every gap with the next action.

After the removal the native files go on changing, so every review becomes `stale` and says nothing about the new files. The job `Check` then runs `ledger.py --recorded`: every claim still names a review, and GitHub is not asked. `cutover.py` never uses it.

**Limits.** GitHub accounts stand for people here. One person with two accounts is not noticed. Whoever makes `FILE` by hand can write anything into it, so `cutover.py` always fetches its own. A verified review is not the approval of the removal. That is a separate decision of the owner.

Review evidence version 2 binds the repository and review commit to the GitHub pull request. The fresh permission response must give the named reviewer write, maintain or admin access. A missing permission response leaves the review unverified or refused. Review scope includes the Git mode of native and test files and detects changed legacy blobs while those files are still tracked. Covered unstaged changes and new files in covered directories make an endorsement stale. Run the lines command on the exact reviewed tree. Refresh old evidence and have reviewers endorse the mode-bound digest before relying on it.

Retained legacy files must match the declared blobs at the reviewed commit and at the current checkout. A later dismissal or request for changes matches the account regardless of login capitalization. If records assign the same review to different revisions, neither can supply evidence until the records agree.
