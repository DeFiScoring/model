# Code index in Go

This maps one repository at one commit. For JavaScript, TypeScript and SQL it gives the same content as `src/index`, and it also reads Python and Rust. The [guide](../../../../docs/index/README.md) explains the index, its limits and its measured precision. It still describes the JavaScript version, which stays in use until a person approves the switch.

```bash
dsi-engineering index build  --repo DIR --name OWNER/REPO --rev REV
dsi-engineering index update --repo DIR --name OWNER/REPO --rev REV --from OLD_REV
dsi-engineering index impact --repo DIR --name OWNER/REPO --rev REV src/store.js#latest
```

- Files are parsed by as many workers as there are processors. The number of workers never changes the result. A cancelled build gives no index.
- Every update checks the digests of the old index and its facts first. An index of the JavaScript version counts as another extractor, so build it again.
- Text with syntax errors is parsed a second time as UTF-16, because the error recovery of Tree-sitter counts bytes and would give other facts.
- The build needs cgo and a C compiler for the Tree-sitter grammars.
- Evaluation content is left out at every depth, and also a copy of it under another name. The rules are in [`internal/evalpath`](../evalpath/README.md), and no policy file can drop them. Their digest is part of the policy digest and of `extractor.evaluation`, so an index that was made under other rules is refused and built again. The JavaScript version knew fewer folders and no copies.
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

## Python and Rust

Version 4 of the extractor reads `.py`, `.rs` and `Cargo.toml` with the pinned Tree-sitter grammars `tree-sitter-python` 0.25.0 and `tree-sitter-rust` 0.24.2. Files are parsed, never imported, expanded or run. The website languages give the same facts and edges as before.

| | Python | Rust |
|---|---|---|
| Symbols | Functions, `async` functions, classes, methods, nested classes, module variables, type aliases. The decorator belongs to the range. An `@overload` or a property setter is no second definition | Functions, structs, enums, unions, traits, types, constants, statics, macros (`name!`), inline modules and the methods of an `impl` or trait (`Type.name`). A symbol of `mod tests { }` is `tests.name` |
| Public | `__all__` if it is a plain list, otherwise no leading underscore | Any `pub`, and `#[macro_export]` |
| Imports | Relative, absolute, aliases, star, re-exports, inside functions, and `importlib.import_module("name")` | `use` with aliases, lists and globs, re-exports, `mod`, `#[path]`, paths without a `use`, and crates of this repository by the name in `Cargo.toml` |
| Tests | `test_*.py`, `*_test.py`, `conftest.py` | Files in `tests/`, and `#[test]` functions beside the code. Such a function is the end of its own `tested-by` edge, and its file is listed under `tests` of an impact answer |

What cannot be known from the text is never guessed:

- A call on a value (`x.save()`), a parameter or a type parameter is only counted, in `unresolved_member_calls` of its file. `self.name()` resolves only when the class or type itself has the method. That is most calls: see the table below.
- **An impact answer therefore misses most callers of a method.** `possible_calls` counts the unresolved calls with the name of a start or of a reached symbol, in files of the same language. Many of them call something else with this name. The member is absent when there are none, so such an answer has the same bytes as one of the JavaScript version. That is still no proof: a call of a parameter (`f()`), a computed name (`x["save"]()`, `getattr`) a method that is passed on or read without a call, and an override that its base class calls through `self` (the edge leads to the method of the base class) are not in it. A change report has the gap `calls_on_values`.
- An absolute Python import depends on where Python is started. It resolves when exactly one directory around the file, or `src` in it, has the package (basis `import_probed`). Two are `ambiguous-import`, and a module that is only elsewhere in the repository is `not-on-a-known-path`. A name that is bound in two ways is ambiguous too.
- A macro is not expanded: `macro-not-expanded`. Types and functions that a macro or `derive` makes are `no-such-export` or `no-such-member`. Calls in the arguments of the standard macros and of `json!` are read. `#[cfg]` is not evaluated, so two variants of one function are `duplicate-symbol`.
- A file that no crate reaches is `module-in-no-crate`. `Cargo.toml` is read line by line: a value over several lines and a renamed dependency are not understood.
- An import of a crate or package from outside has no gap, as for npm packages.
- Go files are listed and searchable by path, but have no symbols.

### Checks

27 December 2026, commit `502b256936156eb0aeffd10cf866431c7ea90882` of this repository, 1,920 indexed files:

| | Indexed files | Excluded files | Symbols | Calls resolved | Calls on values, not resolved | Gaps |
|---|---|---|---|---|---|---|
| Python | 364 | 267 evaluation content | 5,635 | 8,492 edges | 10,358 | 50 |
| Rust | 291 | 0 | 4,639 | 8,375 edges | 31,361 | 1,046, of them 648 macros |
| JavaScript | 598 | 114 evaluation content | 4,772 | 8,611 edges | 22,837 | 339 |
| TypeScript | 22 | 0 | 144 | 138 edges | 219 | 5 |
| Go | 267 | 18 evaluation content | none | none | not counted | none |

| Compared with | What | Result |
|---|---|---|
| `ast` of CPython 3.13 | 4,107 definitions with their ranges, 5,470 imported names | 0 missing, 0 extra. 14 ranges also hold a comment at the end of the last line |
| `syn` 2 | 4,639 Rust definitions by name | 0 missing, 0 extra |
| `jedi` 0.20.2 | 450 random Python call edges | 450 equal |
| `rust-analyzer` 1.97 | 450 random Rust call edges | 439 equal, 10 without an answer from it, and 1 names the same type through `Self` |
| Full builds | Updates over 15 following commits, stored files byte for byte | 15 of 15 equal, 140 files parsed |

`testdata/compare_ast.py` repeats the first comparison: `python3 compare_ast.py REPOSITORY INDEX_FILE`. The samples took 150 random edges of each basis (`call_import`, `call_member`, `call_local`) and asked the other tool for the definition at the called name.

The two samples measure whether an edge is right, not how many edges are missing. The author of the extractor made all of these comparisons.

Another AI session repeated the first comparison at `efd6abf` and measured the missing edges for Python: it ran 15 test folders and looked up each call that it observed. In the index were 6,159 of 6,174 calls by a bare name, 467 of 472 on `self` or `cls`, and **35 of 1,529 on another value or through a module**. It also found that an impact answer did not show this. `possible_calls` is the repair, at commit `154a441260a429582761d784b60605476470e3f2`:

- `Memory.lookup` of `memory/store.py` had no caller and no unresolved reference. Now the answer says 17 possible calls in 11 files.
- Calls on an imported instance (`store.save()`) were counted nowhere, 26 in Python and 820 in JavaScript and TypeScript. The table above is from before and lacks them.
- 6,114 Python calls `x.name()` with the name of a method of this repository, read with CPython's `ast`: 0 without an edge, a gap, a count, or an import that leads outside or has a gap itself.
- The other session traced the 15 folders again at `6c1642a`, Python only: 1,498 of 1,499 observed calls without an edge are now in `possible_calls` of their method. The one left is such an override.
- A full build went from 3.12 to 3.46 s and from 168 to 195 MiB, an update from 1.78 to 1.86 s, and the stored file from 35.7 to 36.2 MB (median of 3 runs).

Median of 3 runs, 4 processors, saving included, on commit `92456b54b60c0da1284a4bc7f6bc884a63c79e35` (1,904 files). "Before" is version 3, which had no symbols for these languages. An update spans 15 merges.

| | Before | Now |
|---|---|---|
| Symbols, edges | 5,724, 22,954 | 15,972, 61,723 |
| Full build | 1.37 s, 92 MiB | 2.95 s, 170 MiB |
| Update | 0.69 s, 94 MiB, 26 files parsed | 1.62 s, 203 MiB, 130 files parsed |
| Stored file | 12 MB | 36 MB |
| Full build of a tree with every file twice | 2.58 s, 137 MiB | 5.59 s, 323 MiB |

`testdata/interop.v4.json` holds two revisions with their stored indexes. A Go test checks that this program still writes them, and `native/python/tests/assistant/test_native_index.py` answers questions from them. After a change on purpose, raise the version and run `go test ./internal/index -run StoredForm -record-interop`.

Three questions on this repository:

```bash
dsi-engineering index impact --repo . --name DeFiScoring/model --rev REV native/python/dsi_intelligence/inference/gateway.py#create_gateway
dsi-engineering index impact --repo . --name DeFiScoring/model --rev REV native/rust/crates/dsi-finance/src/release.rs#method_for
dsi-engineering index find   --repo . --name DeFiScoring/model --rev REV read_private
```

The first reaches `native/python/tests/inference/test_gateway.py`, the second the test `only_a_release_whose_source_was_read_has_a_method`. The third finds nothing at `d0f0463ca7401e66018b153bf67bc9f82fb38638`, where the function was `_private`, and one definition at its child `e4f87f6686cb8febea41a91d7e552c44553a930a`.

Rollback: revert the change and build the indexes again. Both programs refuse an index of another version, so old and new ones are never mixed.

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
### Go source

Extractor v5 reads `.go` and `go.mod` from eligible Git blobs. The standard library AST gives declarations, receiver methods, imports and physical UTF-8 byte ranges. `//line` directives never change citation coordinates. Test files and external test packages have separate scopes. A test that calls a known declaration records the test symbol and the call site's span.

The linker resolves literal imports within one pinned module and package-level functions or methods with a known named receiver type. The package clause supplies the default import name. Build-tag and platform variants, cgo, interfaces, type aliases, promoted or computed receivers, malformed packages, and imports outside the module remain gaps when the graph cannot establish a unique edge. It does not evaluate a build configuration, load modules, execute the repository or invoke a compiler during indexing.

An update relinks every edge against the destination tree. A renamed Go blob can reuse extraction when its role and filename build constraints agree. A rename or deletion still changes the graph and its invalidation set. Rebuild indexes from earlier extractor versions. The common evaluation and secret rules run before blob reads and are shared with the previous release.

A `go.mod` rename invalidates the package identities of unchanged files, including files with no callers or tests in the index. The update reuses their parser facts. `changed` lists the edited paths, and `invalidated` also lists the files whose package identity or dependencies changed.

Historical citations from the repository assistant check the tree at the cited commit. A regular file that copied an evaluation blob from that tree is withheld even if the indexed head has different content. Source citations bind literal Git paths to regular blobs. Go files also participate in the assistant's read-only word-search fallback.

The exclusion rules and digest are still owned by #227. The index and assistant use the shared minimum, and the assistant retains its existing stricter display policy. A change to the shared patterns or content exclusions belongs with the exclusion-policy owner.
