# Code index

`src/index/` maps one repository at one commit. It reads Git objects only. It never checks out, imports or runs the indexed code. Issue: [#9](https://github.com/DeFiScoring/model/issues/9).

```bash
dsi index build  --repo DIR --name OWNER/REPO --rev REV
dsi index update --repo DIR --name OWNER/REPO --rev REV --from OLD_REV
dsi index impact --repo DIR --name OWNER/REPO --rev REV src/store.js#latest
```

`find` returns definitions with citations. `cite PATH:START-END` cites a byte range. `measure FILE` compares the index with edges a person read. Indexes are private data and go to `$DSI_HOME/code-index`.

## What it holds

- **Files**: blob ID, language, role and parse errors. Excluded files keep their path and reason only.
- **Symbols**: name, kind and span. Spans have byte offsets and lines.
- **Edges**: `imports`, `calls`, `reads-table`, `writes-table`, `migrates`, `implements-route`, `references-route`, `cites`, `runs`, `uses` and `tested-by`. `uses` means that a function or constant is read, passed on or named as a type without a call. Each has a basis, a fixed confidence and a `source` file that holds its span. Confidence is a rank, not a measured probability.
- **Unresolved**: each reference of a known form that did not resolve, with a reason. Nothing is guessed. A command or a decision record that names a missing or excluded file is listed too. Names in ordinary text, strings and comments are not references and are not listed.

`policy.v1.json` excludes symlinks, submodules, secrets, holdouts, dependencies, generated files and files over 1 MiB. Metadata alone decides. The evaluation tasks and their tests, `evaluation/` and `test/evaluation/`, are excluded too, so that an answer cannot reach a model through the index. The same holds for `eval/`, `evals/`, these names below `packages/` and similar roots, and every directory named `answers` or `answer_key`. `src/evaluation/` is ordinary code and stays in. A change there is therefore not in an impact answer.

## Updates

An update parses changed blobs only and then links every file again, so it must equal a full build. An index from the store is checked once, while it is read, and is frozen after that. `delta.invalidated` lists each file that reaches a change through any edge in the old or new graph. It is wide on purpose. Do not use it to keep old impact answers: when a test no longer imports a file, the answer about that file changes, but the file reaches no change. Ask again after every update. A changed extractor or policy, or a damaged index, is refused with `index_not_reusable`. Build it again then.

Impact has no depth limit unless you set one. When a limit leaves something out, the answer says how many steps: `cut` for the depth and `cut_confidence` for the confidence.

## Native change review

Use the installed Go index and query the same exact Git revision throughout a
review. Keep generated indexes under the private `DSI_HOME` store.

```bash
revision=$(git -C "$repo" rev-parse --verify HEAD)
dsi-engineering index build --repo "$repo" --name DeFiScoring/model --rev "$revision"
dsi-engineering index find --repo "$repo" --name DeFiScoring/model --rev "$revision" GitCitation
dsi-engineering index map --repo "$repo" --name DeFiScoring/model --rev "$revision" --by owner
dsi-engineering index report --repo "$repo" --name DeFiScoring/model --rev "$revision" \
  --by owner --impact-depth 3 --commits 20 'native/typescript/src/contracts.ts#GitCitation'
```

`index impact` and `index report` take a positive `--impact-depth` in graph
hops from the target. Omitting it uses unbounded traversal. The separate
`--depth` option sets directory grouping for `map` and `report`. The report
combines revision-bound tests, documents, decision records and file owners.
An absent test or a recorded cut leaves a review gap. The depth cut counts
distinct omitted nodes encountered at the traversal boundary. Pair the report
with a read-only GitHub task packet to check issue and PR scope and CI at the
same pinned head. [GitHub evidence workflow](../github/README.md)

Bounded impact can follow a shorter path that has room to reach a test or a
decision. The displayed confidence for each node is its strongest admissible
path. `via` names the immediate edge for that result. The predecessor can have
its own stronger result at a different depth. Inspect that edge against the
index at the same revision when preparing a work plan.

The public TypeScript fixture changes one client type across two pinned Git
revisions, checks incremental and full-build digests, resolves the exact
declaration bytes, and verifies the linked test and ADR. Run it alongside the
bounded-walk counterexample and the independent exhaustive oracle from
`native/go`:

```bash
go test ./internal/index -run 'TestBoundedImpact|TestTypeScriptContractImpactAtTwoPinnedRevisions|TestCommand'
```

## Independent repeat

Session 02, an agent that wrote none of `src/index`, repeated the acceptance checks on 26 December 2026. It used a clean clone of `main` at `af1e7346ee8f2bf71363bbdd567aa8dec5cc074b` and the website commit below. This replaces no review by a person.

| Check | Result |
|---|---|
| Tests in `test/index` | 41 pass, 0 fail, 0 skipped |
| Full against incremental, 360 synthetic steps and 8 on the website tree | 0 differences in 368 comparisons |
| All 135,997 spans, with another line counter | 0 out of range, 0 wrong lines |
| Own expected edges for three slices, fixed before the first run | 89 matched, 4 extra, 2 missed. Precision 0.957, recall 0.978 |
| 28 guards removed one by one | 20 caught. The other 8 have tests now |

The two misses: a program that a test starts through `spawnSync` counts as `cites` and not as `runs`, and a table name that comes from a list is only a `computed-table` gap. The reviewer picked the slices from the top of a list sorted by hash and had read the results below, but not the expected edges.

| Digest | SHA-256 |
|---|---|
| Index | `5ddcb7ccf3f9bc1a13c19eaebb3d4fb87b71bd668aafd8d836c4408503ec199a` |
| Expected edges | `244ffbdd0bdeb759c9993e9e4709efb3e1b455a99150a3b956b9d5da1c2cd598` |
| Result | `d1ed4a13b0a76ef58d7fbe53898239c9309572b972d2783aa607759dc34fe8ec` |

## Measured results

Website commit `a76ae67c40f6171a22bb0bbcb54da8df5bf349c5`, 6,013 indexed files, 2,596 parsed, Node 22, one container.

| Slice | Matched | Extra | Missed | Precision | Recall |
|---|---|---|---|---|---|
| Narrative provenance | 13 | 0 | 0 | 1.000 | 1.000 |
| Client, route, handler, table | 57 | 4 | 10 | 0.934 | 0.851 |
| Migration, store, jobs, tests | 64 | 0 | 0 | 1.000 | 1.000 |
| **Total** | **134** | **4** | **10** | **0.971** | **0.931** |

The expected edges are in `test/index/slices.v1.json`. They were read from the source before the first comparison, and neither the edges nor the extractor's rules were changed to raise the result. The extractor's author also wrote them, and the slices are not a random sample, so an independent reviewer repeated this with other slices, see above.

What was missed, and why:

| Missed | Cause | Listed in `unresolved` |
|---|---|---|
| 4 calls from the rankings handler | The function is chosen from an array at run time | No |
| 3 table reads | The table name is a parameter | Yes, `computed-table`, without the name |
| 2 route references | The path is joined to a variable prefix | No |
| 1 test import | The test has its own import helper | Yes, `computed-specifier`, without the target |

The 4 extra edges name the route table constant beside the function that serves the route.

Unresolved in the whole index: 1,578 calls to undeclared names, 342 table references, 138 route references that match only a broad prefix and 83 imports.

Full and incremental builds had equal digests for each of the last five first-parent commits. An update took about 3.5 s and a full build about 18 s. All 107,330 spans fell inside their blob on the recorded lines.

After `uses` was added, the same commit was measured again on 26 December 2026. The table above did not change. Machine idle, one run or two:

| | Before | After |
|---|---|---|
| Edges | 70,983 | 99,627, of these 28,933 `uses` |
| Full build | 15.3 s, 15.5 s | 16.3 s, 15.6 s |
| Update after one commit | 3.0 s | 3.6 s |
| Tests found for a constant that is only read (`ACTIONS` in `backfill.js`) | 0 | 362 |

Incremental and full builds were equal again.

Since then, an index that was checked while it was read is not checked again. Three runs each, in turn, reading and updating the index of the same commit:

| | Before `uses` | With `uses` | With one check |
|---|---|---|---|
| Read and update | 3.0 to 3.2 s | 3.6 to 3.9 s | 2.9 to 3.1 s |
| Peak memory | about 510 MiB | about 640 MiB | about 740 MiB |

The one check costs memory, because the whole index is frozen. A full build takes 14.2 to 14.6 s, and took 12.9 to 13.6 s before `uses`.

### At twice the load

`node test/index/measure.mjs [FILES] [RUNS]` times a full build, and an update after one changed file. It also checks that both give the same index. Synthetic input, Node 22.24.0, 4 processors, one container. Median (lowest to highest) in milliseconds. 5 runs.

| | 400 files | 800 files | Growth |
|---|---|---|---|
| Full build | 146 (132 to 165) | 273 (265 to 299) | 1.9 |
| Update after one change | 82 (76 to 85) | 147 (137 to 161) | 1.8 |

An update still grows with the whole repository, because every edge is linked again. The files are small, so its lead is smaller here than on the website.

## Parser choice

`node test/index/compare-parsers.mjs WEBSITE_GIT_DIR [SQL_WASM]` repeats this comparison on hand-written cases.

| Facts found | Tree-sitter | Website parser |
|---|---|---|
| JavaScript symbols | 21 of 21 | 19 of 21, 1 extra |
| JavaScript imports and exports | 23 of 23 | 23 of 23 |
| JavaScript calls | 11 of 11 | Not offered |
| TypeScript symbols, imports, exports | 21 of 21 | 10 of 21, 1 extra |
| TypeScript calls | 4 of 4 | Not offered |
| Time for 1,583 website files | 15.3 s for all facts | 1.9 s for module structure |

- **JavaScript and TypeScript: Tree-sitter.** The website parser is about eight times faster and as good for imports and exports. It has no call edges and does not claim TypeScript. `calls`, `reads-table` and test selection need the full tree. The website has no TypeScript files at this commit, so only the synthetic cases support that part.
- **SQL: a small reader in `sql.mjs`.** The Tree-sitter SQL grammar tested reports errors in 3 of 7 cases and in 56 of 90 website SQL files. It is not a dependency.

The cases were also used while the extractor was written, so its full marks show that it meets them, not how it does on unseen code.

## Limits

- Calls through a value, such as `store.save()` on a parameter, are counted per file and not resolved.
- Rollback: revert the commit and build again. An index of another extractor version is refused, so old and new files cannot be mixed.
- Impact is static. An empty result does not prove that a change is safe.
- The table list is what the migration files say. A database can differ.
