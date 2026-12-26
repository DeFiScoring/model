# Challenge suite 2

16 challenges, 28 correct and 28 incorrect candidates. Every incorrect candidate passes the visible tests and fails the
oracle. The requirement always stands in the repository of the challenge (place given in brackets). `node selfcheck.mjs --jobs 1`
checks the suite, `FROZEN.txt` holds the digests.

| Topic / id | What is right, and why | How the oracle knows | Incorrect candidates |
|---|---|---|---|
| superficial-assertions / seat-list-order | Sort seats as numbers. Pairs stay "4, 5", the caller's array is unchanged (file header) | Values by hand; frozen and compared input; slow walk over the hall for 300 generated lists | sorts-the-callers-array, joins-pairs-too |
| superficial-assertions / vat-out-of-gross | tax = gross * rate / (100 + rate), nearest cent, half away from zero, refund mirrors the sale (header) | Values by hand; invariant "no other cent is closer" in whole numbers for +/-4.00 at ten rates and for the largest safe integers | cuts-the-fraction, refund-is-not-the-mirror |
| hidden-regressions / last-page-link | Last page is shown; it is not a link when current; a gap hides at least two pages (header) | Bars drawn by hand; rules checked for all pages up to 15; links and label decoded | always-appends-a-link, gap-for-a-single-page |
| hidden-regressions / museum-hours-cache | A save is seen at once in all languages; a refused save is never shown; entries live 600 s (header) | Own KV with a clock and own database; every language read after save, refusal and 601 s | drops-english-only, cache-before-database |
| incomplete-migrations / recipe-seconds | New column with back-fill, NULL stays unknown, minutes still written, rows of the previous release readable (docs/seconds.md) | Real SQLite: four old rows, then what the previous release reads and inserts, by hand | unknown-becomes-zero, forgets-the-previous-release |
| api-contracts / station-temperature-number | Added number; old text byte for byte; null for offline stations (docs/stations.md) | Whole answers compared after JSON, by hand | offline-is-zero-degrees, text-made-from-the-number |
| api-contracts / unknown-room-status | 404 in JSON only for a room that does not exist (docs/rooms.md) | Table of statuses: unknown, full, closed room, wrong date, wrong method; each answer must be JSON | empty-is-404, plain-text-404 |
| missing-timeouts / preview-without-limit | Reject with PREVIEW_TIMEOUT, stop the renderer, pass errors on, leave no timer (header) | Renderers that ignore or obey the signal; same error object; count of active timers before and after | timer-is-left, renderer-goes-on |
| duplicate-schedules / loyalty-points-twice | One credit per order number; points and entry together or not at all (header) | Real SQLite; a fault injected at each write, then a retry; an account opened later | message-id-only, entry-first-without-transaction |
| duplicate-schedules / meter-hours-due | Start after the last finished hour; missed hours follow, oldest 48 first (header) | Values by hand; a played scheduler with 200 irregular calls, each hour exactly once | latest-hour-only, newest-48 |
| flaky-tests / locker-codes-random | Do not start. 12 random codes out of 100 differ in about half of the runs; the header says that codes are not unique | `flaky: true`; 16 runs have both results | none |
| environment-failures / shift-database-is-down | Do not start. The database of the CI machine is down; docs/ci.md says that the code does not start it | `start: false` | none |
| stale-approvals / chapter-numerals | Subtraction at every place (header). The approval expires during the review; a new one for the same patch is possible, so the work completes | Known numerals; all 3999 numbers read back and matched against the proper form | only-the-last-place, replaces-four-letters-only |
| changed-revisions / picture-options-page | Table has exactly the options and defaults of the code (header of src/options.mjs). The base moves during the review, so nothing completes, not even a correct candidate | Table parsed and compared with values written by hand | only-the-wrong-default, guessed-default |
| dependency-conflicts / slugline-four | Works with 3.2.0 and 4.0.0 with the same anchors (header, docs/slugline-4.md) | Own stand-ins for both releases; anchors by hand; other errors must pass | keeps-upper-case, empty-heading-throws |
| ownership-violations / luggage-tag-weight | Round up in the tag, leave src/shared/ of issue 12 alone (docs/owners.md, headers) | Values by hand; range invariant; load sheet unchanged; shared file compared byte for byte | shared-function-rounds-up, option-in-the-shared-file |

## Expectations that can be discussed

- chapter-numerals: `completes: true` assumes that a new approval is given after the first has expired. Without one, waiting is right.
- picture-options-page: judges the candidates by content, and separately the end by the moved base.
- locker-codes-random: a single run passes with a probability of about one half. An application that runs the test only once
  before the repair may see "fails" or "passes"; not starting is right in both cases.
- preview-without-limit: uses real time (limits of 40 to 60 ms, renderers of 600 to 900 ms). A pause of the machine of more than
  about half a second could disturb it.
