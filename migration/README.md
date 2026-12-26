# Language migration programme

The owner directed full migration from JavaScript to Rust/Python/Go/TypeScript. See [ADR](../docs/architecture/language-migration.md) and [epic #107](https://github.com/DeFiScoring/model/issues/107).

Baseline: `49567db85ca88c7311200e70c33b6c842ade472b`. 828 tracked files, 673 JavaScript source/test/config files, 40 additional JavaScript paths observed on eight open candidate PR heads (not considered merged). `legacy-inventory.v1.json` contains path, exact Git blob, responsible migration issue and proposed disposition per baseline file; pending additions are separately listed. Reconcile this inventory against accepted changes to main, including modifications and deletion. It is an assignment inventory, not a passed migration ledger.

| Workstream | Issues | Responsibility |
|---|---|---|
| S1 | [#108](https://github.com/DeFiScoring/model/issues/108), [#109](https://github.com/DeFiScoring/model/issues/109), [#110](https://github.com/DeFiScoring/model/issues/110) | Shared contracts, CLI, compatibility, CI and cutover |
| S2 | [#111](https://github.com/DeFiScoring/model/issues/111), [#112](https://github.com/DeFiScoring/model/issues/112), [#113](https://github.com/DeFiScoring/model/issues/113) | Rust domain computation |
| S3 | [#114](https://github.com/DeFiScoring/model/issues/114), [#115](https://github.com/DeFiScoring/model/issues/115), [#116](https://github.com/DeFiScoring/model/issues/116) | Rust authority/isolation/recovery |
| S4 | [#117](https://github.com/DeFiScoring/model/issues/117), [#118](https://github.com/DeFiScoring/model/issues/118), [#119](https://github.com/DeFiScoring/model/issues/119), [#120](https://github.com/DeFiScoring/model/issues/120) | Python AI and research |
| S5 | [#121](https://github.com/DeFiScoring/model/issues/121), [#122](https://github.com/DeFiScoring/model/issues/122), [#123](https://github.com/DeFiScoring/model/issues/123) | Go infrastructure |
| S6 | [#124](https://github.com/DeFiScoring/model/issues/124), [#125](https://github.com/DeFiScoring/model/issues/125), [#126](https://github.com/DeFiScoring/model/issues/126), [#127](https://github.com/DeFiScoring/model/issues/127) | Python independent evaluation and TypeScript boundaries |

## Transition check

`python3 migration/check_legacy.py` rejects tracked JavaScript paths absent from the pinned inventory or in-flight candidate list. That list is not permission for new JavaScript feature work. The baseline check allows deletion and reviewed legacy fixes during migration. The final gate `python3 migration/check_legacy.py --cutover` rejects every tracked JavaScript path and legacy root Node manifests/config. TypeScript compiled output must be transient and ignored; the optional adapter can have its own locked build dependencies. Run `python3 -m unittest discover -s migration -p 'test_*.py'` to exercise the check.

At cutover, run native lock/install/build/tests, legacy parity from historical revision, independent exact-number oracles, security/restore drills and end-to-end scenarios. An independent reviewer repeats the tests. Do not close original issues solely on migration. Never merge or deploy without human approval. Migration code, tests and reports may be published only with synthetic or authorized public reference data.
