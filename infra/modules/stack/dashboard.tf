# One CloudWatch dashboard per env (AOTY-41): kamp-aoty-<env>-dashboard.
#
# The free tier covers 3 dashboards of up to 50 metrics each, so the precondition below fails
# the plan past 50. Every metric entry counts, hidden ones feeding an expression included
# (expressions themselves don't); a metric drawn twice (p50 and p95) counts twice. Logs
# Insights widgets count toward no metric limit (they cost per GB scanned, when viewed).
# Lambda Throttles for mb and chart are expected (reserved concurrency: mb_concurrency, chart 1), so they're labelled,
# not alarmed. API Gateway metrics are per stage: per-route data needs detailed metrics, which
# are billed, and the routes are only GET, POST and $default.
#
# No kamp-aoty metric widget is left (AOTY-170, AOTY-171): every value is a plain field on its EMF line
# (the two alarmed metrics are fields too), drawn here by a Logs Insights widget over the same field, so
# the dashboard is the same in every env whatever its metric tier and bills no metric hours.
# tests/test_metric_budget.py checks any kamp-aoty metric named here is still emitted and every
# CamelCase field a query reads is on some line.

locals {
  dashboard_name = "${local.prefix}-dashboard"

  fn = { for k, f in aws_lambda_function.fn : k => f.function_name }
  lg = { for k, g in aws_cloudwatch_log_group.fn : k => g.name }

  lastfm_label = var.environment == "sandbox" ? "Last.fm calls (includes the load-test fake)" : "Last.fm calls"

  dashboard_widgets = [
    { type = "text", width = 24, height = 1, properties = { markdown = "## MusicBrainz lane (mb)" } },
    # Plain fields since AOTY-171 (mb-slow and mb-throttled went, so mb declares no metric). Busy runs
    # only: an empty run has no RunSeconds.
    {
      type = "log", width = 6, height = 6
      properties = {
        title  = "Albums answered per second (misses count; AOTY-12 baseline 1.5-2.3 per client)"
        region = local.region
        view   = "timeSeries"
        query = join(" ", [
          "SOURCE '${local.lg["mb"]}' | filter ispresent(RunSeconds)",
          "| stats (sum(AlbumsResolved) + sum(AlbumsMissed) + sum(AlbumsFailed)) / sum(RunSeconds) as albums_per_s by bin(1h)",
        ])
      }
    },
    {
      type = "log", width = 6, height = 6
      properties = {
        title  = "MusicBrainz 503 share (%; normal 45-78)"
        region = local.region
        view   = "timeSeries"
        query  = "SOURCE '${local.lg["mb"]}' | filter ispresent(RunSeconds) | stats 100 * sum(MbThrottled) / sum(MbRequests) as refused_pct by bin(1h)"
      }
    },
    {
      type = "metric", width = 6, height = 6
      properties = {
        title = "mb queues", region = local.region, period = 300, view = "timeSeries"
        metrics = [
          ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.main["mb-hot"].name, { stat = "Maximum", label = "mb-hot depth" }],
          ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.main["mb-cold"].name, { stat = "Maximum", label = "mb-cold depth" }],
          ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.main["mb-hot"].name, { stat = "Maximum", label = "mb-hot oldest (s)", yAxis = "right" }],
          ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.main["mb-cold"].name, { stat = "Maximum", label = "mb-cold oldest (s)", yAxis = "right" }],
        ]
      }
    },
    {
      type = "log", width = 6, height = 6
      properties = {
        title  = "mb deadline stops (per 5 min)"
        region = local.region
        view   = "timeSeries"
        query  = "SOURCE '${local.lg["mb"]}' | filter ispresent(MbRequests) | stats sum(MbDeadlineStops) as deadline_stops by bin(5m)"
      }
    },

    { type = "text", width = 24, height = 1, properties = { markdown = "## Release index" } },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Index age (hours, mb's latest run; blank = no usable index)"
        region = local.region
        view   = "table"
        query  = "SOURCE '${local.lg["mb"]}' | fields @timestamp, IndexAgeHours | filter ispresent(MbRequests) | sort @timestamp desc | limit 1"
      }
    },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Index use in the mb lane (per hour)"
        region = local.region
        view   = "timeSeries"
        query = join(" ", [
          "SOURCE '${local.lg["mb"]}' | filter ispresent(MbRequests)",
          "| stats 100 * sum(IndexHits) / (sum(IndexHits) + sum(IndexUntrusted) + sum(IndexMisses)) as trusted_hits_pct,",
          "sum(IndexErrors) as index_errors by bin(1h)",
        ])
      }
    },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Index build (daily 06:15 UTC)"
        region = local.region
        view   = "table"
        query = join(" ", [
          "SOURCE '${aws_cloudwatch_log_group.index.name}' | filter ispresent(IndexBuildSeconds)",
          "| stats max(IndexBuildSeconds) as build_seconds, sum(IndexBuildSkipped) as skipped_no_new_dump,",
          "sum(RechecksQueued) as rechecks_queued by bin(1d) as day",
          "| sort day desc",
        ])
      }
    },

    { type = "text", width = 24, height = 1, properties = { markdown = "## Charts" } },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Chart builds (per 5 min)"
        region = local.region
        view   = "timeSeries"
        query  = "SOURCE '${local.lg["chart"]}' | filter ispresent(ChartsBuilt) | stats sum(ChartsBuilt) as built, sum(ChartFailures) as failed by bin(5m)"
      }
    },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Chart build seconds"
        region = local.region
        view   = "timeSeries"
        query  = "SOURCE '${local.lg["chart"]}' | filter ispresent(ChartSeconds) | stats pct(ChartSeconds, 50) as p50, pct(ChartSeconds, 95) as p95 by bin(5m)"
      }
    },
    {
      type = "metric", width = 8, height = 6
      properties = {
        title = "Chart backlog", region = local.region, period = 300, view = "timeSeries"
        metrics = [
          ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.chart.name, { stat = "Maximum", label = "oldest waiting request (s)" }],
          ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.chart.name, { stat = "Maximum", label = "requests waiting", yAxis = "right" }],
        ]
        annotations = { horizontal = [{ label = "alarm (chart-backlog)", value = 1800 }] }
      }
    },

    { type = "text", width = 24, height = 1, properties = { markdown = "## Syncs and the queue" } },
    {
      type = "metric", width = 8, height = 6
      properties = {
        title = "Sync queue", region = local.region, stat = "Maximum", period = 300, view = "timeSeries"
        metrics = [
          ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.main["sync"].name, { label = "waiting" }],
          ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.main["sync"].name, { label = "oldest (s)", yAxis = "right" }],
        ]
        # sync-queue-age (4 h) went with AOTY-171; the guardrails' design line is still ~3.6 h.
        annotations = { horizontal = [{ label = "4 h", value = 14400, yAxis = "right" }] }
      }
    },
    {
      # Past years' syncs (AOTY-164). No age alarm (AOTY-123's decision): a long history backlog is
      # expected, and it no longer holds up the sync queue above.
      type = "metric", width = 8, height = 6
      properties = {
        title = "History sync queue", region = local.region, stat = "Maximum", period = 300, view = "timeSeries"
        metrics = [
          ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.main["sync-history"].name, { label = "waiting" }],
          ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.main["sync-history"].name, { label = "oldest (s)", yAxis = "right" }],
        ]
      }
    },
    {
      type = "metric", width = 8, height = 6
      properties = {
        title = "Sync worker", region = local.region, period = 300, view = "timeSeries"
        metrics = [
          ["AWS/Lambda", "ConcurrentExecutions", "FunctionName", local.fn["sync"], { stat = "Maximum", label = "running (cap: sync_concurrency)" }],
          ["AWS/Lambda", "Duration", "FunctionName", local.fn["sync"], { stat = "p95", label = "p95 duration (ms)", yAxis = "right" }],
        ]
      }
    },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Syncs done and failed (per 5 min)"
        region = local.region
        view   = "timeSeries"
        query  = "SOURCE '${local.lg["sync"]}' | filter source = \"sync\" | stats sum(SyncsDone) as syncs_done, sum(SyncFailures) as sync_failures by bin(5m)"
      }
    },
    {
      type = "metric", width = 8, height = 6
      properties = {
        title = "Dead-letter queues", region = local.region, stat = "Maximum", period = 300, view = "timeSeries"
        metrics = concat(
          [for k, q in aws_sqs_queue.dlq : ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", q.name, { label = k }]],
          [["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.chart_dlq_fifo.name, { label = "chart" }]],
        )
      }
    },
    {
      type = "log", width = 12, height = 6
      properties = {
        title  = "Sync outcomes (last period)"
        region = local.region
        view   = "table"
        query  = "SOURCE '${aws_cloudwatch_log_group.fn["sync"].name}' | filter source = \"sync\" | stats count(*) as syncs, sum(first_sync) as first, avg(seconds) as avg_s, sum(LastfmCalls) as lastfm by outcome | sort syncs desc"
      }
    },
    {
      # Each queue's syncs and how long they waited (AOTY-164): the sync line's plain fields queue and
      # queue_wait_s. A line from before AOTY-164 has no queue field and counts as sync.
      type = "log", width = 12, height = 6
      properties = {
        title  = "Syncs by queue (wait in seconds)"
        region = local.region
        view   = "table"
        query  = "SOURCE '${aws_cloudwatch_log_group.fn["sync"].name}' | filter source = \"sync\" | fields coalesce(queue, \"sync\") as q | stats count(*) as syncs, avg(queue_wait_s) as avg_wait_s, max(queue_wait_s) as max_wait_s, avg(seconds) as avg_s, sum(LastfmCalls) as lastfm by q"
      }
    },
    {
      type = "log", width = 12, height = 6
      properties = {
        title  = "Sync requests by outcome (api)"
        region = local.region
        view   = "table"
        query  = "SOURCE '${aws_cloudwatch_log_group.fn["api"].name}' | filter source = \"api\" | stats count(*) as requests by outcome | sort requests desc"
      }
    },
    # Groups and sign-in (AOTY-53): EMF fields, not metrics, so these cost nothing. Group creates
    # and adds are the "created" and "added" outcomes; auth_failures is the alarmed metric.
    {
      type = "log", width = 12, height = 6
      properties = {
        title  = "Group writes and sign-ins (api)"
        region = local.region
        view   = "table"
        query = join(" ", [
          "SOURCE '${aws_cloudwatch_log_group.fn["api"].name}'",
          "| filter source = \"api\" and ispresent(action) and action != \"sync\"",
          "| fields coalesce(outcome, auth) as result",
          "| stats count(*) as requests, sum(AuthFailures) as auth_failures by action, result",
          "| sort requests desc",
        ])
      }
    },
    {
      type = "log", width = 12, height = 6
      properties = {
        title  = "Group builds per hour (chart)"
        region = local.region
        view   = "table"
        query = join(" ", [
          "SOURCE '${aws_cloudwatch_log_group.fn["chart"].name}'",
          "| filter ispresent(groups_built)",
          "| stats sum(groups_built) as built, sum(groups_coalesced) as coalesced,",
          "max(group_seconds_max) as slowest_s, max(group_members_max) as biggest by bin(1h) as hour",
          "| sort hour desc",
        ])
      }
    },

    # Cookie-free visit counts (AOTY-64): every user and group page load POSTs its sync, and the
    # API access log has the method, path and status, so ad blockers can't hide these the way they
    # hide gtag. The user query only sums: never `stats by` the path, which would put usernames
    # on the dashboard. Group slugs are fine (AOTY-38), but only 2xx ones, so a made-up slug
    # someone POSTs (a 404) never shows.
    {
      type = "text", width = 24, height = 2
      properties = {
        markdown = join(" ", [
          "## Visits (AOTY-64): page loads counted from the API access log.",
          "Set the dashboard to 1 week for daily rows (days are UTC; the first and last are partial).",
          "A new arrival counts twice (the intro's check, then the chart page); cooldown answers count;",
          "the intro page itself isn't counted; `serve_shell --proxy` previews count in the env they proxy.",
        ])
      }
    },
    {
      type = "log", width = 12, height = 6
      properties = {
        title  = "Visits per day (answered; refused = throttled, paused or bad names)"
        region = local.region
        view   = "table"
        query = join(" ", [
          "SOURCE '${aws_cloudwatch_log_group.api_access.name}'",
          "| filter method = \"POST\" and path like /\\/api\\/(users|groups)\\/[^\\/]+\\/sync$/",
          "and path not like /\\/api\\/users\\/(-smoke-|__smoke__)\\//",
          "| fields strcontains(path, \"/api/users/\") as user_page, strcontains(path, \"/api/groups/\") as group_page,",
          "status like /^2/ as answered",
          "| stats sum(user_page * answered) as user_visits, sum(group_page * answered) as group_visits,",
          "sum(1 - answered) as refused by bin(1d) as day",
          "| sort day desc",
        ])
      }
    },
    {
      type = "log", width = 12, height = 6
      properties = {
        title  = "Top groups by visits (answered)"
        region = local.region
        view   = "table"
        query = join(" ", [
          "SOURCE '${aws_cloudwatch_log_group.api_access.name}'",
          "| filter method = \"POST\" and status like /^2/ and path like /\\/api\\/groups\\/[^\\/]+\\/sync$/",
          "| parse path /\\/api\\/groups\\/(?<group>[^\\/]+)\\/sync$/",
          "| stats count(*) as visits by group",
          "| sort visits desc",
          "| limit 10",
        ])
      }
    },

    { type = "text", width = 24, height = 1, properties = { markdown = "## API and guardrails" } },
    {
      type = "metric", width = 8, height = 6
      properties = {
        title = "HTTP API", region = local.region, stat = "Sum", period = 300, view = "timeSeries"
        metrics = [
          ["AWS/ApiGateway", "Count", "ApiId", aws_apigatewayv2_api.http.id, "Stage", "$default", { label = "requests" }],
          ["AWS/ApiGateway", "4xx", "ApiId", aws_apigatewayv2_api.http.id, "Stage", "$default", { label = "4xx (incl. throttles)" }],
          ["AWS/ApiGateway", "5xx", "ApiId", aws_apigatewayv2_api.http.id, "Stage", "$default", { label = "5xx (incl. busy/paused 503s)" }],
          ["AWS/ApiGateway", "Latency", "ApiId", aws_apigatewayv2_api.http.id, "Stage", "$default", { stat = "p95", label = "p95 latency (ms)", yAxis = "right" }],
        ]
      }
    },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Sync requests (api, per 5 min)"
        region = local.region
        view   = "timeSeries"
        query  = "SOURCE '${local.lg["api"]}' | filter source = \"api\" and ispresent(SyncRequests) | stats sum(SyncRequests) as sync_requests by bin(5m)"
      }
    },
    # The access log, by the api-5xx filter's rule (api.tf), so every env has it, not only prod's
    # filter metric: 5xx that aren't the api's own 503s (an integration error message isn't "-").
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Server errors (not deliberate 503s, per 5 min)"
        region = local.region
        view   = "timeSeries"
        query = join(" ", [
          "SOURCE '${aws_cloudwatch_log_group.api_access.name}'",
          "| filter status like /^5/ and (status not like /^503$/ or error != \"-\")",
          "| stats count(*) as server_errors by bin(5m)",
        ])
      }
    },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "${local.lastfm_label} (every function, per minute)"
        region = local.region
        view   = "timeSeries"
        query = join(" ", [
          "SOURCE '${local.lg["mb"]}' | SOURCE '${local.lg["chart"]}' | SOURCE '${local.lg["sync"]}' | SOURCE '${local.lg["api"]}'",
          "| filter ispresent(LastfmCalls) | stats sum(LastfmCalls) as lastfm_calls by bin(1m)",
        ])
      }
    },
    # Plain fields since AOTY-171 (lastfm-errors and guardrail-bad-value went).
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Last.fm failed calls (after retries, per 5 min)"
        region = local.region
        view   = "timeSeries"
        query = join(" ", [
          "SOURCE '${local.lg["mb"]}' | SOURCE '${local.lg["chart"]}' | SOURCE '${local.lg["sync"]}' | SOURCE '${local.lg["api"]}'",
          "| filter ispresent(LastfmErrors) | stats sum(LastfmErrors) as failed_calls by bin(5m)",
        ])
      }
    },
    {
      type = "log", width = 8, height = 6
      properties = {
        title  = "Bad guardrail values (api; the ERROR log line names the parameter)"
        region = local.region
        view   = "timeSeries"
        query  = "SOURCE '${local.lg["api"]}' | filter ispresent(GuardrailBadValue) | stats sum(GuardrailBadValue) as bad_values by bin(5m)"
      }
    },
  ]

  # Metric entries have a namespace and a name (2+ elements); expressions are one-element lists.
  dashboard_metric_count = sum([
    for w in local.dashboard_widgets : length([for m in try(w.properties.metrics, []) : m if length(m) >= 2])
  ])
}

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = local.dashboard_name
  dashboard_body = jsonencode({ widgets = local.dashboard_widgets })

  lifecycle {
    precondition {
      condition     = local.dashboard_metric_count <= 50
      error_message = "The dashboard has ${local.dashboard_metric_count} metrics: past 50 it leaves the free tier ($3/month)."
    }
  }
}
