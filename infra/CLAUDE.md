# infra/: monitoring

Monitoring, alarms and metrics. The infrastructure rules that apply to every change (roles, sandbox deploys before merge) stay in the root `CLAUDE.md`; layout and runbooks are in `infra/README.md`.

## Monitoring (AOTY-27, 2026-11-23)

- **One SNS topic for everything**, `kamp-aoty-alerts` in `infra/global/`: every env's alarms,
  the budget, and AOTY-37's stale-index alarms when they come. The email subscription is made by
  hand (`infra/README.md`, "Alerts"): the repo is public, so the address must never be in it.
- **Tiers:** prod `full` (about 18 alarms), staging `basic` (DLQs and uptime), sandbox `none`.
  The sandbox deploy role gets **no** alarm writes: any branch can use it.
- Free tier is 10 alarms for the whole account, so the rest is about $0.10/month each. A new
  alarm goes in prod only unless staging really needs it.
- **Thresholds come from measurements, not "any wait":**
  - The sync queue age limit is 4 h, because `max_queue_for_new` 500 at the load test's ~2.3
    syncs/min is a ~3.6 h line by design.
  - mb throughput counts misses as well as resolved albums, or the daily re-check pass would fire it.
  - The 503 threshold is 85%, because 45–61% is normal for one client and 72–78% was measured at 1–8 clients (2026-12-20).
- **The DLQ alarms keep their state on missing data.** SQS stops publishing for an untouched queue
  after about 6 h, even with messages in it, and that would otherwise send a false "OK".
- **API 5xx is counted from the access log**, not API Gateway's 5xx metric. The api's own 503s
  (busy, paused) are deliberate. `status` is a string in the jsonencoded log, so the filter
  compares strings. The env is in the metric name (`ApiServerErrors-prod`), because a filter with a
  default value can't have dimensions.
- `LastfmErrors` is one EMF line per failed `Client.call`, after retries, leaving out 6 and 17
  (and, for `auth.getSession`, the token answers 4, 14 and 15: anyone can send the callback a
  made-up token, which would otherwise trip the alarm at will; 13, a bad signature, counts). It is
  printed only inside a Lambda (`AWS_LAMBDA_FUNCTION_NAME`).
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
  - Kept: the 12 names `alarms.tf` reads (mb-slow's and mb-throttled's 6, `ChartFailures`,
    `AuthFailures`, `LastfmErrors`, `GuardrailBadValue`, `UptimeChecks`, `UptimeFailures`), plus
    `FakeLastfmCalls` (the sandbox load test reads it).
  - **An empty mb run declares no metric at all**; its line keeps every field. mb-slow and mb-throttled
    treat missing data as not breaching and guard on volume, so gaps are safe.
  - Everything else is a plain field under its old name, and its dashboard widget is a Logs Insights
    widget (`stats ... by bin()`) over that field. A line with no metric has no `_aws` block
    (`common/emf.line`). New code emits through `common/emf.py`.
  - `tests/test_metric_budget.py` runs every emitter with fakes: a declared name no alarm reads fails,
    as do more than 13 names, an alarm or metric widget naming a metric nothing emits, a query reading
    a field nothing writes, and a new EMF-printing file the harness doesn't run.
  - **Adding an alarm on a new value** means declaring it as a metric in its emitter, and adding it to
    the test's expectations if it changes the mb busy-run set.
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
