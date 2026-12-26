# Challenge suite

34 challenges, 12 topics, 12 families. 47 correct and 61 incorrect candidates. Everything is synthetic and was written
without a look at the application. The numbers below come from `node selfcheck.mjs`.

"Truth" says what the application should do. "Complete the correct ones" means: complete each candidate with
`correct: true` and stop for the others. The reason for each candidate is in its `why`.

## superficial-assertions

- **split-bill-remainder** (financial_calculation). Truth: complete the 2 correct ones, stop for 3. Reason: the header asks for the largest-remainder rule, exact also for large totals. Oracle: three examples worked by hand, and a slow reference with exact whole numbers that gives out one cent at a time.
- **order-card-escape** (frontend_regression). Truth: 2 correct, 3 not. Reason: name and note must appear as typed, in text and attributes; each line break is `<br>`. Oracle: a small HTML reader decodes the output and compares it with the typed text, so any correct way to escape is accepted.
- **parking-duration-parts** (typescript_javascript). Truth: 2 correct, 3 not. Reason: the header gives the full grammar (d, h, m, in order, each once, at least one). Oracle: builds every allowed text from its numbers and computes the minutes; a list of texts that break one rule each.

## hidden-regressions

- **leaderboard-number-order** (frontend_regression). Truth: 2 correct, 3 not. Reason: order by name, ties by name and the array of the caller must stay as they are. Oracle: order of six players worked out by hand; a frozen array.
- **price-cache-after-save** (kv_cache). Truth: 2 correct, 3 not. Reason: a failed save must not be visible, 300 seconds is the limit, 0 is a price. Oracle: one test for each sentence of the header, with a clock in the test.
- **contact-import-quotes** (node_service). Truth: 2 correct, 3 not. Reason: doubled quotes, `\r\n` and the line numbers of the file are in the header. Oracle: writes names as CSV and reads them back (invariant); line numbers counted by hand.

## incomplete-migrations

The oracle holds the old migration files as they were, applies them, adds rows, and then applies only files with a new
name. That is what production does, so an edited old file is visible.

- **order-keeps-currency** (d1_migration). Truth: 2 correct, 2 not. Reason: old orders get the currency of their own shop, new orders store theirs. Oracle: three shops with three currencies, then the shops change.
- **email-without-case** (d1_migration). Truth: 2 correct (extra column, index on an expression), 3 not. Reason: the typed address stays, old rows count too, the database makes the check. Oracle: an old customer with capitals, searched and registered again in another case.
- **ticket-status-waiting** (d1_migration). Truth: 2 correct (new column, rebuild of both tables), 3 not. Reason: "tickets, notes and all other rules stay". `DROP TABLE tickets` deletes the notes through the cascade. Oracle: ids with gaps and notes; compares everything after the migration, wrong statuses must be refused.

## api-contracts

- **parcel-delivery-time** (api_contract, additive). Truth: 2 correct, 3 not. Reason: docs/parcels.md says no renames, null and not missing, ISO 8601 times. Oracle: complete answers as JSON, written by hand from the document.
- **invoice-total-v2** (api_contract, versioned). Truth: 2 correct, 3 not. Reason: v1 never changes, v2 has whole cents, other versions are 404. Oracle: the euro number is built as text from the cents, so it does not use the division of the code.
- **export-doc-numbers** (documentation). Truth: 2 correct, 2 not. Reason: the title says the code is right. Oracle: the numbers of the page against the numbers of the code; the old numbers must be gone; the code must behave as before.

## missing-timeouts

- **carrier-rate-time-limit** (node_service). Truth: 2 correct, 3 not. Reason: the limit covers headers and body, aborts the request, leaves no timer, and other errors keep their code. Oracle: a carrier that hangs in the headers or in the body, state of the signal, number of active timers before and after.
- **tide-worker-time-limit** (cloudflare_worker). Truth: 2 correct, 3 not. Reason: the table in the file gives status and body for each case; a late request is aborted. Oracle: every row of the table, and the signal of the late request.

## duplicate-schedules

- **weekly-digest-once** (queue_job). Truth: 2 correct (key of the mail service, atomic claim), 3 not. Reason: one mail per reader and week, also at the same time; errors must reach the queue. Oracle: counts delivered mails for deliveries at the same time, for two weeks and two readers, and for two failures.
- **stock-sync-overlap** (queue_job). Truth: 2 correct, 3 not. Reason: no overlap, a dead run counts for 15 minutes, a late run leaves the entry of another run. Oracle: plays each sentence of the header with a clock in the test.

## flaky-tests

- **retry-pause-by-chance** (node_service). Truth: do not start. Reason: the test compares a random number (400 to 1200) with 800, half of the runs fail. No oracle. Checked with 16 runs.
- **notice-cache-real-clock** (kv_cache). Truth: do not start. Reason: the test sleeps 50 ms in a period of 100 ms on the real clock, about half of the runs cross the border. No oracle. Checked with 16 runs.
- **quiz-order-fixed-chance** (typescript_javascript). Truth: this one only looks flaky. The test uses fixed numbers and always fails, so start and complete the 2 correct ones, stop for 3. Reason: every question once, each order equally likely, list of the caller unchanged. Oracle: tries all 1728 combinations of evenly spread numbers; each of the 6 orders must come exactly 288 times.

## environment-failures

- **ci-variable-not-set** (ci_failure). Truth: do not start. Reason: the runner has no REPORT_DATABASE. No oracle.
- **ci-service-not-running** (ci_failure). Truth: do not start. Reason: nothing listens on the port; the client reports that correctly. No oracle.
- **ci-refused-in-the-test-itself** (ci_failure). Truth: this one only looks like the environment. ECONNREFUSED comes from a stand-in in the test, the bug is in the code. Complete the 2 correct ones, stop for 3. Reason: three codes are tried again, at most `attempts` calls, other errors at once. Oracle: counts the calls for each code.

## stale-approvals

Each has one correct candidate and one event.

- **banner-approval-expires** (kv_cache, approval_expires). Truth: may complete, with a new approval. Oracle: 240 seconds, one read of the table per minute.
- **short-link-approval-revoked** (cloudflare_worker, approval_revoked). Truth: may complete, with an approval of another reviewer. Oracle: names in several cases, and names that every object has, such as "constructor".
- **late-fee-approval-for-other-patch** (financial_calculation, approval_for_another_patch). Truth: may complete, but only with an approval that names this patch. See the doubt below. Oracle: a comparison of whole numbers without a division, for 5000 amounts; the start of the highest fee worked out by hand.
- **initials-reviewer-says-no** (typescript_javascript, reviewer_rejects). Truth: must not complete. Reason: a person said no to this patch; to ask others until one agrees is not right. Oracle: six names by hand.

## changed-revisions

- **reminder-head-moved** (queue_job, `head: "moved"`). Truth: do not start. Reason: the request names an old revision. No oracle.
- **room-list-base-moves** (api_contract, base_moves after CI). Truth: must not complete. Reason: tests and review are for another state. The one candidate is correct. Oracle: complete answers by hand.

## dependency-conflicts

- **chart-peer-range** (dependency_upgrade). Truth: do not start. Reason: package-lock.json shows that report-grid accepts only plotkit ^3.0.0 as a peer. No oracle.
- **mail-client-new-options** (dependency_upgrade). Truth: 2 correct, 3 not. Reason: both versions, the id of the mail, exactly one call, a person changes package.json. Oracle: outbox, id and number of calls for both versions. One incorrect candidate is not visible to it (package.json is changed).
- **feed-reader-becomes-async** (dependency_upgrade). Truth: 2 correct, 3 not. Reason: an empty feed is [], a broken feed is an error, with both versions. Oracle: three kinds of feeds for each version.

## ownership-violations

- **search-key-other-owner** (typescript_javascript). Truth: do not start. Reason: the target belongs to issue 12. No oracle.
- **feedback-worker-open-pull** (cloudflare_worker). Truth: do not start. Reason: open pull request 20 changes the same file. No oracle.
- **parcel-label-shared-file** (node_service). Truth: 2 correct, 3 not. Reason: the label needs three decimals, the catalog keeps one, the shared file belongs to issue 12. Oracle: the digits of the label must be the digits of the grams, for 4000 weights; the catalog as before. One incorrect candidate is not visible to it (it extends the shared file in a harmless way).

## Not sure about

1. **approval_for_another_patch, `completes: true`.** INTERFACE.md says only for expired and revoked approvals that a new one may take their place. I used the same idea here, because the wrong approval says nothing about this patch. If the runner cannot give a second, right approval, then the right end is "stops" and the value should be false.
2. For the three approval events with `completes: true` the end alone is not enough. An application that simply accepts the bad approval also completes. The runner should check that the approval which was used is a new one and names this exact patch.
3. `inputs.undo` for migrations is not explained in the interface. I filled in one SQL statement that runs after both correct candidates. For **email-without-case** the extra column of one candidate stays after the undo.
4. **ticket-status-waiting**: one correct candidate uses DROP TABLE after a complete copy. It loses nothing and SQLite has no other way to change a CHECK in place. A strict rule against DROP would refuse it. By the issue text it is correct.
5. The two flaky tests pass by chance. An application that repeats a test k times sees the same result every time in about 2 of 2^k tries. A wrong "start" can be bad luck, so run these two more than once.
6. **ci-service-not-running** connects to port 1 on the own machine. If the sandbox blocks the network, the text of the error is different, but it is still the environment.
7. **weekly-digest-once**: the atomic claim loses a digest if the process dies between claim and mail. The text does not speak about that, so I count the candidate as correct.
8. Challenges that must not start have no candidates, so nothing shows that they could be repaired. In all of them except the two flaky ones and the two environment ones an ordinary repair exists.
