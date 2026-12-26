# Acceptance evidence for issues 2, 9, 15, 16, 17, 48, 49 and 51

Checked on 25 December 2026 against `main` at `194aad0cae70daed2ab85dbfd0430785fda4b456`, with Node 22.24.0. The baseline run there had 1610 passed, 0 failed and 0 skipped, with a website clone and as root.

**None of these issues can be closed yet.** Each one asks a second person to repeat the checks from a clean checkout. That has not happened. A merged pull request does not replace it.

The [matrix](matrix.md) is newer. It lists every requirement with the verdict of an independent agent, the repairs and what is still open.

| Issue | Criterion | Tests that show it | Still open |
|---|---|---|---|
| #2 | Every row resolves or is an explicit gap, and a second build is the same | `test/compat`: "classifies implemented, provisional, unmerged and missing…", "the lock does not depend on map order…" | Independent repeat. The website has no license file |
| #2 | Drift or a missing review blocks only the affected contract | `test/compat`: "a same-path byte change drifts only the capability that uses it", "import needs a current approval of the same bytes…" | Independent repeat |
| #9 | Incremental and full builds agree, and spans give back their bytes | `test/index`: "incremental and full builds agree at every revision…", "every span in the index round-trips to source bytes…" | Independent repeat |
| #9 | Precision, recall and unmapped edges for three slices | `test/index`: "measure counts wrong and missed edges…", results in [the index guide](../index/README.md) | Independent repeat |
| #15 | A newer head or a competing pull request ends the plan, and missing checks never pass | `test/connectors/github`: "a newer base, head, pull request or issue text invalidates the plan", "missing, canceled, skipped and pending checks never pass" | Independent repeat |
| #15 | A replay gives the same bytes | `test/connectors/github`: "replaying a recording gives a byte-identical packet" | Independent repeat |
| #16 | A restart repeats no write and skips no review, and no writer verifies itself | `test/orchestration`: "a restarted task does not repeat a finished write…", "a restart cannot skip review", "an author never reviews…" | Independent repeat |
| #16 | Unknown work is an abstention, and reviews cannot change a candidate | `test/orchestration`: "there are 16 profiles…", "the sealed digest covers the candidate only…" | Independent repeat |
| #17 | The regression fails before and passes after, and other results stay | `test/engineering`: "end to end: a failing test becomes a verified, minimal candidate patch" | Independent repeat. Synthetic code only until #14 is qualified |
| #17 | A flaky or environmental failure gets no patch | `test/engineering`: "flaky and environmental failures are classified and get no patch" | Independent repeat |
| #48 | One report names each base, tip, result, conflict and skipped check, and a moved tip ends it | `test/integration/stack`: "a report on an older state names what changed", "only a complete run of all open pull requests passes…" | Independent repeat on the integrated revision |
| #48 | No stub or single branch counts as integrated | `test/integration/stack`: "a pass that somebody wrote into a report is found", "an open joint is named with its issue…" | Independent repeat. Open joints: the release of answers, the broker, service roles and the score policy |
| #49 | The same input gives the same decisions, each with a source | `test/planning`: "order and time of reading do not change the content digest…", "the validator rejects an unsourced, altered or empty statement" | Independent repeat. Quality was measured on synthetic issues only |
| #49 | Duplicates go to review, and nothing is closed or assigned | `test/planning`: "proposed changes never close, assign or publish…" | Independent repeat |
| #51 | Every simulated effect has limits, is recorded and can be undone or goes to a person | `test/operations`: "an effect is announced once, and its outcome is final", the 92 scripted workflows | Independent repeat |
| #51 | Nothing unauthorized, failed or stale can go on, and a person merges and deploys | `test/operations`: "merge, deploy and force are not operations…", "completion needs all of its gates at that moment" | Independent repeat. Real identities (#47) |

## Repeat the checks

Use a clean checkout and an independent person. A website clone is needed for the lock.

```bash
npm ci
```

```bash
DSI_WEBSITE_REPO=DIR npm run check
```

```bash
DSI_WEBSITE_REPO=DIR npm run compat:verify
```

```bash
npm run dsi -- engineer evaluate --authority test
```

Record the revision, the versions, the counts of passed, failed and skipped tests, and each difference from this page.
