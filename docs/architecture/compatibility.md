# Website compatibility

DSI depends on interfaces in `DeFiScoring/website`. This record pins them so that a change upstream is seen before it is relied on. Owner: #2.

| File | Role |
|---|---|
| `compat/int-map.v1.json` | Input, written by hand: which files implement each of INT-001 to INT-072, and which model issues use them |
| `compat/website.lock.json` | Generated: commit, blob ID, SHA-256, size, declared status and pending pull requests for each file |
| `compat/reviews.v1.json` | Human approvals for importing a file. Empty today |
| [compatibility-matrix.md](compatibility-matrix.md) | Generated view of the lock |

## States

| State | Meaning |
|---|---|
| `implemented` | Every listed file is on the pinned revision, a test exists, and each contract declares itself `accepted` or `final` |
| `provisional` | Code is on the pinned revision, but a contract is proposed, provisional, undeclared or absent, or a listed file is missing |
| `unmerged` | The code exists only in a named open pull request |
| `missing` | No code was found at the pinned revision or in those pull requests |

At `ea48e264fc64`, no upstream contract declares itself accepted, so no row is `implemented`. That is about review status, not about whether code exists: 70 rows have both code and a test file. INT-058 and INT-059 exist only in website pull request 1414.

## Import gate

`dsi compat gate PATH --rev origin/main` allows an import only when all of these hold:

1. the file is present in the lock and has not drifted at the revision after `--rev`. Without `--rev` nobody compared the bytes, so an approved file is refused with `drift_not_checked`;
2. a human approval covers the exact path, SHA-256 and licence result;
3. the licence result is `cleared`;
4. the approval is currently valid.

Each answer names `locked_commit` and `compared_commit`. An old revision can only show what had changed by then, so use the newest one. More than one `--rev` is refused.

The gate refuses every file today. It blocks only the file asked about. Reading the pinned revision for analysis stays allowed.

## Rebuild

Discovery reads Git objects. It does not check out, import or run anything upstream. The clone needs the pinned commit and the pull request heads:

```bash
git clone https://github.com/DeFiScoring/website ../website
```

```bash
git -C ../website fetch origin refs/pull/1414/head refs/pull/1417/head refs/pull/1418/head
```

```bash
DSI_WEBSITE_REPO=../website npm run compat:verify
```

`verify` exits 0 only when the rebuilt lock and matrix are byte-identical to the committed files. CI runs it.

## Refresh

1. Run `dsi compat drift --rev origin/main`. Exit 4 lists the changed files, INT rows and affected model issues.
2. Update `product.baseline` and the pull request heads in the map. Move files whose pull request merged. Add new files.
3. Run `dsi compat lock`, review the diff, and open a pull request that names both revisions.
4. An approval in `reviews.v1.json` stops applying when the bytes change. Ask for a new review instead of editing the digest.

To roll back, revert that pull request. The previous lock stays reproducible because it names immutable commits.

## Speed

`node test/compat/measure.mjs [FILES] [RUNS]` times the lock build. Synthetic input, Node 22.24.0, 4 processors, one container. Median (lowest to highest) in milliseconds.

| 400 files | 800 files | Growth |
|---|---|---|
| 34 (32 to 47) | 59 (54 to 65) | 1.7 |

That is about 12,000 and 13,500 files per second, from 10 runs. A map change builds the whole lock again.

## Limits of this audit

- The map was curated from upstream file headers, contracts and documentation at the pinned revision. The website issue texts were not read, so titles for INT-031 to INT-072 are summaries.
- "Pending" covers only pull requests 1414, 1417 and 1418. It was derived from Git ancestry. Other open website pull requests were not surveyed.
- The presence of a test file is recorded. Upstream tests were not run.
- The research documents in Drive were not available to this session, so nothing here was reconciled with them.
