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
  - The 503 threshold is 85%, because 45–61% is normal.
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
  concurrency stays 1, so a straggling async invoke is throttled, never run alongside. Why: with async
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
    (`tests/test_chartq.py`). Runbook: `infra/README.md`, "Chart queue".
- **Chart requests are never dropped silently** (AOTY-140, 2026-12-19). The chart invoke config's max
  event age is 6 hours (the maximum, was 1), with an `on_failure` destination, the SQS queue
  `kamp-aoty-<env>-chart-dlq`. The chart builder drains it at the end of each run (not restyle or delete
  runs), while time allows, up to `FAILED_PER_RUN` (5):
  - `EventAgeExceeded` records are replayed through the same dispatch, deduped by target, each deleted
    just before its replay (at most once);
  - `RetriesExhausted` records (a run that timed out or ran out of memory) are logged and dropped, never
    replayed: they'd kill the next run too;
  - pending passes aren't replayed (the 10-minute schedule runs one).
  - No new alarm: prod's `chart-events-dropped` (`AsyncEventsDropped`) fires on an expiry anyway. EMF plain
    fields `failed_replayed`, `failed_crashed`, `failed_skipped`. The invoke config `depends_on` the role
    policy: Lambda checks the role's SendMessage when the destination is written.
- **Lambda's `AsyncEventAge` is in milliseconds**, unlike SQS ages (seconds). The `chart-event-age`
  threshold was first written as 1800, meaning 1.8 s; it's 1,800,000 now (fixed in AOTY-41).

## Dashboard and metrics (AOTY-41, 2026-11-23)

- **One dashboard per env**, `kamp-aoty-<env>-dashboard` (`infra/modules/stack/dashboard.tf`). A
  precondition keeps it at **50 metrics or fewer**: the free tier is 3 dashboards of 50 metrics
  each. Hidden metrics that feed an expression count; expressions and Logs Insights widgets don't.
- **Every metric name costs about $0.30/month per env.** So the sync and api *outcomes* are plain
  EMF fields, not metrics, and the dashboard's Logs Insights tables break them down. New code
  emits through `common/emf.py`.
- **`LastfmCalls` is one metric that every function adds its own run's calls to.** `Client.calls`
  is a running total for the warm container, so always take a difference (snapshot before, subtract
  after, in a `finally`). The load-test fake emits `FakeLastfmCalls` per call, so the two never
  count the same call.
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
- `IndexDumpAgeHours` is left out, not 0, when the dump's age is unknown (0 read as "fresh").
- **The budget is account-wide**, because kamp-site shares the account and a cost allocation tag
  only counts from the day it was activated.
- **A sync that runs out of time continues in a fresh message** (AOTY-46, `sync/handler._continue`):
  same FIFO group, a unique dedup id, `continuation` counted in the body. Re-receiving the same
  message counted every continuation toward `maxReceiveCount` 5, so a long first sync reached the
  DLQ without failing. It still re-receives (and the DLQ bounds it) when a run made no progress,
  after 20 continuations, or when the send fails.
