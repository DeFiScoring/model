# Read-only GitHub evidence

`src/connectors/github/` turns public GitHub metadata into an immutable, read-only task packet for one issue. Issue: [#15](https://github.com/DeFiScoring/model/issues/15).

```bash
dsi github record --request request.json --allow-network
dsi github packet --request request.json --recording FILE
dsi github check  --request request.json --recording NEWER_FILE --packet packet.json
```

- `record --previous FILE` asks GitHub only for what changed since an earlier recording. The new recording holds every answer and can be replayed alone.
- `packet --tasks FILE` compares the plan with a list of active tasks. Without the list, the packet has the gap `active_tasks_unknown`. Without `ownership` it has `ownership_unknown`.

`record` is the only step that uses the network. It reads `api.github.com` with GET and stores the answers in `$DSI_HOME/github`. `packet` and `check` work offline from a recording.

## Request

A `dsi.github-request.v1` file has `repo`, `issue`, `scope` (`read`, `write`, `exclude`), `profile`, `budget` and `max_age_ms`. Optional fields:

- `pull`: the plan's own pull request. CI then binds to its head and to `pull_request` runs. Without it, CI binds to the default branch and `push` runs.
- `required`: checks as `{ "name", "workflow" }`. A job name alone is not enough, because any workflow can use it.
- `artifacts`: artifact names whose digest may be recorded. Content is never downloaded. A name that no run has is the gap `artifact_missing`.
- `queue`: the commit of a merge queue. Its `merge_group` result is a second verdict, `queue_ci`. The branch of the run must name the pull request and its target branch. The queue commit must have the current head as a parent. A queue that squashes or rebases does not show this, so its result stays unproven (`queue_commit_not_bound_to_head`). Its other parent must be the current base. A queue that put another pull request in between, or a base that moved since, gives `queue_commit_has_another_base`.
- `ownership`: a path to an ownership file.

## Rules

- **Read only.** The client builds GET requests to ten kinds of metadata endpoint. Logs, contents, comments and downloads are not among them, and a page link cannot leave the repository.
- **Unknown is not empty.** A missing page, loop, repeated item, short total or page limit marks a list incomplete. When the list of open pull requests or their files is incomplete, there is no plan.
- **A rate limit stops the snapshot.** The client does not wait or retry.
- **Only success passes.** Missing, canceled, skipped, pending, stale and unknown checks give `incomplete`.
- **Checks bind to commit, event, run and attempt.** The newest run and its latest attempt decide. A job that passed earlier carries over only when the whole rerun succeeded. A `merge_group` result never counts for a pull request.
- **A read that is out of date does not pass.** When a newer attempt starts between two requests, the check is `unknown`.
- **Each run names its workflow.** `workflows` has the ref, the commit and the called workflows with their commits. GitHub names no commit for the ref itself.
- **A pull request can change its own check.** `required_workflow_changed_by_this_pull_request` says so.
- **Mixed outcomes are kept.** `mixed_outcomes` names a check that both failed and passed on one commit. #17 uses it as evidence of a flaky failure.
- **Text is data.** Titles and bodies lose secrets, private links, email addresses, control and hidden characters, and HTML comments. Issue evidence is `untrusted`. Paths, job names and workflow names are cleaned too. When cleaning changes a path, the file list is incomplete, because a comparison would prove nothing. Branch names and user names are not kept.

A plan is blocked by an open pull request for the same issue or paths, a path owned by another issue, an active task on the same paths, a closed issue, an old snapshot or a branch that moved during the read. `check` reports why an older packet is invalid. A packet is replaced, never patched.

The native Go reader binds each page to its original endpoint and fixed filters. Numbered pages must be consecutive. When a list is rechecked, the original and new response bytes and next link must agree. Issue and pull detail responses must name the requested object. A competing pull request whose head or base differs between enumeration and detail leaves the changed path scope incomplete. The reader also rechecks the plan's pull request and default branch before it returns.

The Go reader omits changed filenames held by the shared evaluation rules under #227 and marks the scope incomplete. GitHub snapshots contain metadata. The index checks for byte-identical copies when it reads the corresponding Git tree.

## Speed

`node test/connectors/github/measure.mjs [PULL_REQUESTS] [RUNS]` replays a recording with 20 items per page and builds the packet. Synthetic input, Node 22.24.0, 4 processors, one container. Median (lowest to highest) in milliseconds. 20 runs.

| 200 open pull requests | 400 | Growth |
|---|---|---|
| 10 (8 to 14) | 20 (18 to 28) | 1.9 |

This has no network time. Every open pull request adds requests to a live recording.

## Limits

- The packet and request formats are provisional until #2 and #16 review them.
- Issue links come from the pull request title and body, up to 65,536 characters. A longer text is cut and blocks the plan. Links made in the GitHub sidebar are not seen.
- Required checks come from the request. This client does not read branch protection.
- A failed check that you did not list as required gives `check_failed_that_is_not_listed_as_required`. It does not change the verdict.
- `check` answers `required_checks_changed` when the request names other required checks than the plan relied on.
- A comment that holds a second `<!--` marks the text as cut, because GitHub may show the part between them.
- Sanitizing matches known secret formats, and a password in a sentence only when it has a digit. It cannot find every secret, so recordings stay private.
- All tests use synthetic answers. The new fields have not been compared with a live recording.
- Packets of the earlier version have no `queue_ci`, so build them again. Rollback: revert the commit and build the packets again. Recordings stay readable in both directions.
- `--allow-network` stands in for the capability broker of #3.
