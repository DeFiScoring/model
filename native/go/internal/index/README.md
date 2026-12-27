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
- `native/python/eval/` is excluded as a whole, because the evaluator moved there. The policy of the JavaScript version does not know that folder, so the digest of the policy differs.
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
