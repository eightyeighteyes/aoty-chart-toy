# infra/: monitoring

Monitoring, alarms and metrics. The infrastructure rules that apply to every change (roles, sandbox deploys before merge) stay in the root `CLAUDE.md`; layout and runbooks are in `infra/README.md`.

## Monitoring (AOTY-27, 2026-11-23)

- **One SNS topic for everything**, `kamp-aoty-alerts` in `infra/global/`: every env's alarms,
  the budget, and AOTY-37's stale-index alarms when they come. The email subscription is made by
  hand (`infra/README.md`, "Alerts"): the repo is public, so the address must never be in it.
- **Ten alarms plus one, all prod (AOTY-171, AOTY-155's option F1, user decision 2026-12-22):** `dlq-chart`,
  `dlq-sync`, `dlq-mb-hot`, `dlq-mb-cold`, `uptime-failing`, `uptime-silent`, `chart-backlog`, `api-5xx`,
  `chart-failures`, `mb-hot-age`. That's the account's free 10 alarm units; an 11th is ~$0.10/month, and a
  metric-math alarm bills a unit per inner metric (none is left). `tests/test_alarm_set.py` holds each env
  to the list, so **adding an alarm is a cost decision for the user**, and it fails the test until the
  list changes.
  - **Eleven since AOTY-164 (user decision 2026-12-22, option A):** `dlq-sync-history`, the history sync
    queue's own DLQ alarm (from the DLQ for_each), is the one deliberate unit past the free ten (~$0.10/month).
    A combined metric-math `dlq-sync` would have billed the same two units, and a shared DLQ would have lost
    history's own redrive target.
  - Tiers (`alarms`): prod `full`, staging and sandbox `none`. `basic` (DLQs + uptime) is valid but unused.
    The sandbox deploy role gets **no** alarm writes: any branch can use it.
  - Gone: staging's six, the Lambda `*-errors`, the `*-recursion-dropped`, `sync-queue-age`,
    `lastfm-errors`, `guardrail-bad-value`, `auth-failures`, `api-errors`, `mb-slow`, `mb-throttled`. Their
    values are dashboard widgets (`infra/README.md`, "Without an alarm").
- **Metrics follow the alarm tier (AOTY-171):** every function gets `AOTY_METRICS = var.alarms`, and
  `common/emf.TIERS` says what each tier declares: `full` `ChartFailures`, `UptimeFailures` (and
  `FakeLastfmCalls`, the sandbox load test's), `basic` `UptimeFailures`, `none` nothing. Any other metric
  passed to `emf` is written as a plain field. Unset means `full` (tests, laptop tools).
  - Every emitter goes through `common/emf.py` (uptime, lastfm, guardrails and fakelastfm were hand-built).
  - `tools/load_test.py` sets sandbox's tier to `full` for its run (with `LASTFM_FAKE`) and back to `none`.
- **One uptime metric (AOTY-171):** `uptime-silent` alarms on the `SampleCount` of `UptimeFailures`,
  which every run writes (0 when fine); `UptimeChecks` is gone. It treats missing data as breaching, so
  the alarm change and dropping the metric shipped together (prod applies Terraform before the code
  upload, the safe order). A prod uptime function without `AOTY_METRICS` full/basic would trip it.
- **Thresholds come from measurements, not "any wait":** the mb lane's normal (1.5–2.3 albums/s per
  client; 45–61% 503s for one client, 72–78% at 1–8) is now only the dashboard's, since `mb-slow` and
  `mb-throttled` went.
- **The history sync queue (AOTY-164)** has its DLQ alarm (`dlq-sync-history`, prod) and **no age alarm** (AOTY-123's decision 5). The dashboard has
  its depth and age (two AWS/SQS metrics, well inside the 50 since AOTY-170's trim) and a "Syncs by
  queue" Logs Insights table (`queue`, `queue_wait_s`).
- **The DLQ alarms keep their state on missing data.** SQS stops publishing for an untouched queue
  after about 6 h, even with messages in it, and that would otherwise send a false "OK".
- **API 5xx is counted from the access log**, not API Gateway's 5xx metric. The api's own 503s
  (busy, paused) are deliberate. `status` is a string in the jsonencoded log, so the filter
  compares strings. The env is in the metric name (`ApiServerErrors-prod`), because a filter with a
  default value can't have dimensions.
- `LastfmErrors` (a plain field since AOTY-171) is one EMF line per failed `Client.call`, after
  retries, leaving out 6 and 17 (and, for `auth.getSession`, the token answers 4, 14 and 15: anyone can
  send the callback a made-up token; 13, a bad signature, counts). It is printed only inside a Lambda
  (`AWS_LAMBDA_FUNCTION_NAME`).
- **Chart requests go through a FIFO queue** (AOTY-144, 2026-12-19), `kamp-aoty-<env>-chart.fifo`, all in one
  message group `charts`, via `common/chartq.send_chart` (sync, mb, api) or the aws CLI (the schedule,
  `rebuild_charts`, `beta_group`). FIFO delivers one at a time, so builds stay serial; reserved
  concurrency stays 1, so a stray direct invoke is throttled, never run alongside. Why: with async
  invokes every request arriving mid-run was throttled into growing back-off (staging: ~22-minute waits,
  966 throttles an hour, while the builder was a third busy).
  - **Every send has its own `MessageDeduplicationId`:** identical bodies are real requests (two restyles,
    a delete after a recreate, a pending poke after a processed one). The queue's content dedup exists for
    the Scheduler alone, which can't set an id.
  - Mapping: batch 1, no `scaling_config` (AWS refuses a `maximum_concurrency` above the function's
    reserved concurrency, and its floor is 2: the first staging deploy failed on it), `ReportBatchItemFailures`;
    visibility = the
    300 s timeout + 30; `maxReceiveCount` 2, then `chart-fifo-dlq.fifo` (`dlq-chart`). The handler takes
    `{"Records"}` (each body a request, returning exactly `{"batchItemFailures"}`) or a direct event.
  - Alarms: `chart-backlog` is the queue's `ApproximateAgeOfOldestMessage` > 30 min (replacing
    `chart-event-age` and `chart-events-dropped`). Nothing invokes the chart function directly
    (`tests/test_chartq.py`), and since AOTY-149 no function role may: only principals covered by the CI
    role's `kamp-aoty-<env>-*` wildcard can. Runbook: `infra/README.md`, "Chart queue".
- **The chart builder has no async path** (AOTY-145, 2026-12-19). AOTY-140's 6-hour invoke config, its
  `on_failure` queue `kamp-aoty-<env>-chart-dlq` and the builder's drain of it (`_drain_failed`, the EMF
  fields `failed_*`) are gone. A stray async invoke still runs, under Lambda's defaults (6 h, 2 retries, no
  destination); `chart-fifo-dlq.fifo` + `dlq-chart` is the only chart DLQ. `CHART_FUNCTION` and the
  `lambda:InvokeFunction` grants on chart (api, sync, mb) went with AOTY-149, after v1.14.0 was in prod
  (prod's apply runs before its code upload, so they had to outlive AOTY-144's release). The api's `Deps`
  has no Lambda client. `test_the_async_chart_path_is_retired` guards it. mb's role lost its last invoke
  grant (the AOTY-58 self-ARN) and `Deps.lambda_` with AOTY-167; sync's invoke of mb stays.
- **Lambda's `AsyncEventAge` is in milliseconds**, unlike SQS ages (seconds). AOTY-41 found the
  `chart-event-age` threshold written as 1800, meaning 1.8 s. That alarm went with AOTY-144; mb's
  async metrics still use milliseconds.

## Dashboard and metrics (AOTY-41, 2026-11-23)

- **One dashboard per env**, `kamp-aoty-<env>-dashboard` (`infra/modules/stack/dashboard.tf`). A
  precondition keeps it at **50 metrics or fewer**: the free tier is 3 dashboards of 50 metrics
  each. Hidden metrics that feed an expression count; expressions and Logs Insights widgets don't.
- **A metric name only where an alarm reads it (AOTY-170, after AOTY-155's cost findings).** A name
  is billed (~$0.30/month per env past the account's free 10) for every hour it gets a datapoint.
  Before this, ~40 names x 3 envs were ~$18 of ~$20/month, 82% of it the mb lane's empty 5-minute runs
  declaring ~20 names in every env, sandbox included.
  - Since AOTY-171 only 2 names are metrics, in prod only: `ChartFailures` and `UptimeFailures` (plus
    `FakeLastfmCalls` during a sandbox load test). mb, the api's auth lines, Last.fm errors and guardrail
    values declare none.
  - Everything else is a plain field under its old name, and its dashboard widget is a Logs Insights
    widget (`stats ... by bin()`) over that field; no kamp-aoty metric widget is left. A line with no
    metric has no `_aws` block (`common/emf.line`). New code emits through `common/emf.py`.
  - `tests/test_metric_budget.py` runs every emitter with fakes, once per tier: each tier must declare
    exactly the names its alarms read; an alarm or metric widget naming a metric nothing emits fails, as
    do a query reading a field nothing writes and a new EMF-printing file the harness doesn't run.
  - **Adding an alarm on a new value** means adding its name to `common/emf.TIERS` (and declaring it in
    its emitter), and the alarm to `tests/test_alarm_set.py`'s list: a user decision past eleven.
  - Logs Insights queries are checked only by running them (`aws logs start-query`), not by `validate`.
- **`LastfmCalls` is one field that every function's line carries with its own run's calls**; the
  dashboard sums it across log groups. `Client.calls` is a running total for the warm container, so
  always take a difference (snapshot before, subtract after, in a `finally`). The load-test fake emits
  the metric `FakeLastfmCalls` per call, so the two never count the same call.
- The api counts a POST sync's outcome once, in the dispatcher, from the response
  (`api_core.sync_outcome`), so every return path is covered. Status polls aren't counted.
- API Gateway graphs are per stage. Per-route metrics would need detailed metrics, which are billed.
- **Visits (AOTY-64, 2026-11-27)** are counted from the API access log, because ad blockers drop
  gtag. Every page load, and every year or window changed in place (AOTY-130), POSTs its sync.
  - The user query only sums: never `stats by` the path, which would put usernames on the
    dashboard.
  - Group slugs show only for 2xx answers, so a made-up slug (a 404) never appears.
  - The query leaves out CD's smoke-test name, so keep the two in step.
  - Queries in HCL strings need `\\/` for a regex slash; HCL refuses `\/`. Check a new one by
    rendering it (a scratch config with the same `join`) and running it with
    `aws logs start-query`.
- `IndexDumpAgeHours` (a plain field since AOTY-170) is left out, not 0, when the dump's age is
  unknown (0 read as "fresh").
- **The budget is account-wide**, because kamp-site shares the account and a cost allocation tag
  only counts from the day it was activated.
- **A sync that runs out of time continues in a fresh message** (AOTY-46, `sync/handler._continue`):
  same FIFO group, a unique dedup id, `continuation` counted in the body. Re-receiving the same
  message counted every continuation toward `maxReceiveCount` 5, so a long first sync reached the
  DLQ without failing. It still re-receives (and the DLQ bounds it) when a run made no progress,
  after 20 continuations, or when the send fails.
