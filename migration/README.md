# Language migration programme

The owner directed full migration from JavaScript to Rust/Python/Go/TypeScript. See [ADR](../docs/architecture/language-migration.md) and [epic #107](https://github.com/DeFiScoring/model/issues/107).

`legacy-inventory.v1.json` is the assignment of the files, not a record of what is done:

- `baseline`, `49567db`: 828 tracked files, 673 of them JavaScript, each with its Git blob, its issue and what should happen to it.
- `pending_candidates`: 40 JavaScript files that were in open pull requests then. All are merged now.
- `reference`, `315d506`: the version of `main` that ports are compared with. When a reviewed JavaScript fix is merged later, move `reference` in the same or the next pull request of #110.

`ledger.py` also counts files that came later and are in no list.

| Workstream | Issues | Responsibility |
|---|---|---|
| S1 | [#108](https://github.com/DeFiScoring/model/issues/108), [#109](https://github.com/DeFiScoring/model/issues/109), [#110](https://github.com/DeFiScoring/model/issues/110) | Shared contracts, CLI, compatibility, CI and cutover |
| S2 | [#111](https://github.com/DeFiScoring/model/issues/111), [#112](https://github.com/DeFiScoring/model/issues/112), [#113](https://github.com/DeFiScoring/model/issues/113) | Rust domain computation |
| S3 | [#114](https://github.com/DeFiScoring/model/issues/114), [#115](https://github.com/DeFiScoring/model/issues/115), [#116](https://github.com/DeFiScoring/model/issues/116) | Rust authority/isolation/recovery |
| S4 | [#117](https://github.com/DeFiScoring/model/issues/117), [#118](https://github.com/DeFiScoring/model/issues/118), [#119](https://github.com/DeFiScoring/model/issues/119), [#120](https://github.com/DeFiScoring/model/issues/120) | Python AI and research |
| S5 | [#121](https://github.com/DeFiScoring/model/issues/121), [#122](https://github.com/DeFiScoring/model/issues/122), [#123](https://github.com/DeFiScoring/model/issues/123) | Go infrastructure |
| S6 | [#124](https://github.com/DeFiScoring/model/issues/124), [#125](https://github.com/DeFiScoring/model/issues/125), [#126](https://github.com/DeFiScoring/model/issues/126), [#127](https://github.com/DeFiScoring/model/issues/127) | Python independent evaluation and TypeScript boundaries |

## What is here

| Path | Purpose |
|---|---|
| [`ledger.py`](ledger.py), [`reviews.py`](reviews.py), [`parity/`](parity/README.md), [`stores.v1.json`](stores.v1.json) | Which file, command and store is ported, and what shows it |
| [`register.py`](register.py), [`register.md`](../docs/migration/register.md) | Every file that is left, who still uses it and what is missing |
| [`contracts/`](contracts/README.md) | Vectors, reference clients and the process protocol |
| [`cli/`](cli/README.md) | The native command line next to the JavaScript one |
| [`oracle/`](oracle) | Calls functions of the frozen JavaScript version |
| [`stack/`](stack/README.md) | Do the open pull requests work together? |
| [`install.py`](install.py), [`state.py`](state.py), [`rehearse.py`](rehearse.py), [`core.sh`](core.sh) | Installation, copies of private data, rehearsal of the removal. See [the guide](../docs/migration/README.md) |

## Progress

`python3 migration/ledger.py` prints the state for each issue. It counts every file of the inventory and every file that came to the repository later. When a reviewed fix changes a JavaScript file that is already ported, its claim becomes stale. `--complete` is one condition for the cutover. A review counts only when GitHub confirms it and nothing that it covers has changed, see [`reviews.py`](parity/README.md#reviews). It cannot tell whether a review is good, and it approves nothing.

## Transition check

`python3 migration/check_legacy.py` rejects tracked JavaScript paths absent from the pinned inventory or in-flight candidate list. That list is not permission for new JavaScript feature work. The baseline check allows deletion and reviewed legacy fixes during migration. The final gate `python3 migration/check_legacy.py --cutover` rejects every tracked JavaScript path and legacy root Node manifests/config. TypeScript compiled output must be transient and ignored; the optional adapter can have its own locked build dependencies. Run `python3 -m unittest discover -s migration -p 'test_*.py'` to exercise the check.

At cutover, run native lock/install/build/tests, legacy parity from historical revision, independent exact-number oracles, security/restore drills and end-to-end scenarios. An independent reviewer repeats the tests. Do not close original issues solely on migration. Never merge or deploy without human approval. Migration code, tests and reports may be published only with synthetic or authorized public reference data.
