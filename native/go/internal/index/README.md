# Code index in Go

This maps one repository at one commit and gives the same content as `src/index`. The [guide](../../../../docs/index/README.md) explains the index, its limits and its measured precision. It still describes the JavaScript version, which stays in use until a person approves the switch.

```bash
dsi-engineering index build  --repo DIR --name OWNER/REPO --rev REV
dsi-engineering index update --repo DIR --name OWNER/REPO --rev REV --from OLD_REV
dsi-engineering index impact --repo DIR --name OWNER/REPO --rev REV src/store.js#latest
```

- Files are parsed by as many workers as there are processors. The number of workers never changes the result. A cancelled build gives no index.
- Every update checks the digests of the old index and its facts first. An index of the JavaScript version counts as another extractor, so build it again.
- Text with syntax errors is parsed a second time as UTF-16, because the error recovery of Tree-sitter counts bytes and would give other facts.
- The build needs cgo and a C compiler for the Tree-sitter grammars.
- Evaluation content is left out at every depth, as `testdata/evaluation-paths.v1.json` lists it. The Python readers are tested with the same list. Planning and repair take the rules from this policy. The policy of the JavaScript version knew fewer folders, so its digest differs.
- `docs/evaluation/` describes the method, so only answers and held-out folders below it are left out. A folder `src/evaluation/` counts as ordinary code. Python leaves it out.
- The digest of the extractor covers the sources of this package. A change in `jsre` or `wire` that alters facts needs a new extractor version by hand. Other programs accept an index by the name `dsi-index` and the version, so raise the version whenever facts, symbols or edges can change. A test fails when the recorded answers or the grammars change and the version does not.

## Go against the first implementation

Checked on 26 December 2026 against the JavaScript of `49567db85ca88c7311200e70c33b6c842ade472b`. The `extractor` record differs, because it names the parser and holds the digest of its source. Everything else was compared.

| Input | Compared | Differences |
|---|---|---|
| This repository at that commit | 694 files, 5,011 symbols, 21,118 edges, 281 unresolved, facts of 635 files | 0 |
| Website commit `a76ae67c40f6171a22bb0bbcb54da8df5bf349c5`, full build | 6,013 files, 34,206 symbols, 99,627 edges, 2,164 unresolved, facts of 2,596 files | 0 |
| Same commit, update from its first parent | Index, facts, delta, 4 impact answers and the measured slices | 0 |
| 310 synthetic repositories with 3 revisions each | 14,570 checks of index, facts, delta and impact | 0 |
| 68,911 synthetic sources, many of them damaged | Facts | 0 |

620 of these sources and 14 of these repositories stay in `testdata` and run with the tests.

Time and peak memory, both on the same machine with 4 processors. Other work ran at the same time (load 13 to 19), so compare the columns with each other and with nothing else. The website has 2 runs, the synthetic input 5 with the median shown. A build includes saving, and an update includes reading the old index.

| | JavaScript | Go |
|---|---|---|
| Website, full build | 23.8 s and 34.3 s, 768 to 881 MiB | 8.5 s and 11.7 s, 238 to 270 MiB |
| Website, update after one commit | 6.4 s and 4.6 s, 692 to 755 MiB | 3.5 s and 3.2 s, 316 to 344 MiB |
| 400 files, full build | 402 ms, 88 MiB | 130 ms, 18 MiB |
| 800 files, full build | 577 ms, 96 MiB | 213 ms, 23 MiB |
| 400 files, update | 176 ms, 91 MiB | 70 ms, 18 MiB |
| 800 files, update | 240 ms, 98 MiB | 121 ms, 24 MiB |

`go test -run '^$' -bench Index ./internal/index` in `native/go` times both sizes again, without the store.

On the same day the built program and `dsi index` each indexed two commits that were not used while this was written: `315d506cc887fe0871a93ced8a59ce8870487e5a` of this repository and `d740b7258cf955ba16dcd1bbd9726634cf62a8a4` of the website. Everything in the stored files is equal except the extractor and the digests that follow from it.

## Architecture map, history and change report

The JavaScript version has none of these. Each answer names the commit and has a digest, and is advice that permits nothing.

```bash
dsi-engineering index map     --repo DIR --name OWNER/REPO --rev REV [--by directory|owner] [--depth N] [--format json|mermaid] [--limit BYTES]
dsi-engineering index history --repo DIR --name OWNER/REPO --rev REV [--commits N] [--since UTC] [--limit N] [PATH[#SYMBOL]...]
dsi-engineering index report  --repo DIR --name OWNER/REPO --rev REV [--commits N] [--since UTC] [--limit N] [--confidence N] PATH[#SYMBOL]...
```

**Map.** An area is a directory (two levels, unless `--depth` says otherwise) or the issue that owns the files in `contracts/ownership.v1.json`. For each area it lists files, roles, symbols, entry points, tables, owners and dependencies with the number and lowest confidence of the edges.

- `dependencies_complete` is false when an unresolved reference, an excluded file or a syntax error can hide a dependency. An empty list then proves nothing. Most areas of a real repository are incomplete, because calls through a value are never resolved.
- A client depends on the handler of the route that it uses. A `tested-by` edge is no dependency of the code on its test. Two areas that share a table are not shown as dependent, but both list the table.
- Cycles follow imports, calls and uses only. A document that names a file makes no cycle.
- An entry point is a route, a file that a manifest runs or a file that a workflow runs. Other ways to start code are not known.
- `without_tests` lists areas with source files in which no test imports or calls a file directly.
- The Mermaid text has a size limit. Its last box says how many areas and dependencies were left out.

**History.** It reads commits from the object database, at most 2,000 unless `--commits` says otherwise.

- `complete` is true only when every reachable commit was read. A limit and a shallow clone are gaps with a count. The oldest commits of a shallow clone are never shown as the origin of their files.
- A rename counts only when Git finds the same content and no other file of the commit has it. A rename with an edit is a delete and an add, so the history of the file ends there.
- A merge counts for a file only when it differs from every parent. It never counts for files that change together. Neither does a commit with more than 30 files.
- The history of a symbol is the history of its file.
- An answer has no field for authors or addresses. Subjects are cleaned like GitHub text, and names of people that the history knows are replaced. A name that stands nowhere else, such as a first name alone, can remain. The subject is withheld when the commit touched a held-out or secret file.

**Report.** `facts` comes from the edges alone. `statistics` counts the past. A file that often changed together can add a test under `more_tests`, and it can never remove one from `tests_to_run`.

### Checks

26 December 2026, on `49567db85ca88c7311200e70c33b6c842ade472b` of this repository (R) and website commit `a76ae67c40f6171a22bb0bbcb54da8df5bf349c5` (W):

| Check | R | W |
|---|---|---|
| Areas, dependencies between them, cycles of areas, cycles of files | 85, 392, 2, 0 | 101, 790, 2, 3 |
| Dependencies and cycles against a second program that reads the stored index | 0 differences | 0 differences |
| Order and changed files of every commit against `git log`, 432 and 655 commits | 0 differences in 2,393 | 0 differences in 2,077 |
| History of single files against `git log --follow -M100%`, without merges | 144 of 144 equal | 153 of 153 equal |

W is a shallow clone, so 67 commits at its edge are gaps and not part of the comparison.

Milliseconds, 40 runs, 4 processors with much other work (load 12 to 43). Twice the load is the same index with a second copy of every file for the map, and all commits instead of half of them for the others. The time to load the index is not included.

| | R p50 / p95 | R twice | W p50 / p95 | W twice |
|---|---|---|---|---|
| Map | 51 / 76 | 75 / 104 | 234 / 375 | 440 / 553 |
| History of the repository | 91 / 122 | 140 / 187 | 365 / 443 | 525 / 693 |
| Report on one file | 119 / 150 | 158 / 218 | 298 / 379 | 414 / 553 |
