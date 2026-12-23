# CloudWatch alarms (AOTY-27). Every one emails the global kamp-aoty-alerts topic (infra/global/
# alerts.tf; the subscription is made by hand, so no address is in this public repo), on ALARM and
# on OK. var.alarms picks the set: "full" (prod) is the eleven below, "basic" the DLQs and the uptime
# check (no env uses it since AOTY-171), "none" (staging, sandbox) nothing. Each description links to
# its runbook entry in infra/README.md, "Alarms".
#
# The set is AOTY-155's option F1 (AOTY-171, user decision 2026-12-22): the account's first 10 alarm
# units are free, so prod keeps ten, the ones that guard real failures users would meet, plus one
# deliberate eleventh: dlq-sync-history (AOTY-164, user decision 2026-12-22, ~$0.10/month), from the DLQ
# for_each. A metric-math alarm bills one unit per inner metric, so none is left (a combined dlq-sync
# would have cost the same unit). tests/test_alarm_set.py holds
# each env to the list, and tests/test_metric_budget.py each metric tier (AOTY_METRICS, functions.tf)
# to the metrics its alarms read. Removed with F1: staging's six, the Lambda *-errors, the
# *-recursion-dropped (mb no longer self-invokes; sync's continuations are capped at 20 and end in the
# DLQ), sync-queue-age, lastfm-errors, guardrail-bad-value, auth-failures, api-errors (api-5xx covers
# it), mb-slow and mb-throttled (mb-hot-age covers what users feel).
#
# Thresholds and why (the README has more):
# - DLQs: any message. Missing data keeps the state: SQS stops publishing for a queue nobody
#   calls (about 6 h), even with messages in it, and that mustn't read as "resolved".
# - uptime-silent counts UptimeFailures' samples: every run writes it (0 when fine), so fewer than one
#   an hour, three hours running, means the schedule or the function stopped (AOTY-171: one uptime metric).
# - The history sync queue (AOTY-164) has its DLQ alarm (dlq-sync-history) and no age alarm (AOTY-123's decision): a long history backlog is
#   expected and holds up no one else.
# - The api's own 503s (busy, paused) are deliberate, so API Gateway's 5xx metric isn't used: a
#   metric filter on the access log counts 5xx that aren't the api's 503 (api.tf).

locals {
  alerts_topic_arn = "arn:aws:sns:${local.region}:${local.account}:kamp-aoty-alerts"
  runbook          = "https://github.com/eightyeighteyes/aoty-chart-toy/blob/main/infra/README.md"

  dlq_alarms = merge({
    # The chart queue's (AOTY-144): a request whose run failed twice (a crash or a timeout).
    dlq-chart = {
      summary   = "A chart request failed twice and is in the chart queue's dead-letter queue."
      anchor    = "dlq-messages"
      namespace = "AWS/SQS"
      metric    = "ApproximateNumberOfMessagesVisible"
      dims      = tomap({ QueueName = aws_sqs_queue.chart_dlq_fifo.name })
      stat      = "Maximum"
      period    = 300
      evals     = 1
      op        = "GreaterThanThreshold"
      threshold = 0
      missing   = "missing"
    }
    }, {
    for k, q in aws_sqs_queue.dlq : "dlq-${k}" => {
      summary   = "A ${k} message failed 5 times and is in its dead-letter queue."
      anchor    = "dlq-messages"
      namespace = "AWS/SQS"
      metric    = "ApproximateNumberOfMessagesVisible"
      dims      = tomap({ QueueName = q.name })
      stat      = "Maximum"
      period    = 300
      evals     = 1
      op        = "GreaterThanThreshold"
      threshold = 0
      missing   = "missing"
    }
  })

  basic_alarms = merge(local.dlq_alarms, {
    uptime-failing = {
      summary   = "kamp.fm's AOTY page, health or a chart failed the uptime check two hours running."
      anchor    = "uptime-failing"
      namespace = "kamp-aoty"
      metric    = "UptimeFailures"
      dims      = tomap({ Environment = var.environment })
      stat      = "Sum"
      period    = 3600
      evals     = 2
      op        = "GreaterThanOrEqualToThreshold"
      threshold = 1
      missing   = "notBreaching"
    }
    uptime-silent = {
      summary   = "The uptime check hasn't reported for 3 hours: its schedule or function stopped."
      anchor    = "uptime-silent"
      namespace = "kamp-aoty"
      metric    = "UptimeFailures"
      dims      = tomap({ Environment = var.environment })
      stat      = "SampleCount" # runs: one sample each, 0 failures included
      period    = 3600
      evals     = 3
      op        = "LessThanThreshold"
      threshold = 1
      missing   = "breaching"
    }
  })

  full_alarms = merge(local.basic_alarms, {
    mb-hot-age = {
      summary   = "An album users are waiting on has been in mb-hot over 30 minutes."
      anchor    = "mb-hot-age"
      namespace = "AWS/SQS"
      metric    = "ApproximateAgeOfOldestMessage"
      dims      = tomap({ QueueName = aws_sqs_queue.main["mb-hot"].name })
      stat      = "Maximum"
      period    = 300
      evals     = 3
      op        = "GreaterThanThreshold"
      threshold = 1800
      missing   = "notBreaching"
    }
    api-5xx = {
      summary   = "The API answered 5 or more server errors (not its deliberate busy/paused 503s) in each of two 5-minute windows."
      anchor    = "api-5xx"
      namespace = "kamp-aoty"
      metric    = local.api_server_errors_metric # the env is in the name (api.tf)
      dims      = tomap({})
      stat      = "Sum"
      period    = 300
      evals     = 2
      op        = "GreaterThanOrEqualToThreshold"
      threshold = 5
      missing   = "notBreaching"
    }
    # A failed user or group build is caught and counted, never a Lambda error (AOTY-53).
    chart-failures = {
      summary   = "3 or more chart builds (users' or groups') failed in an hour."
      anchor    = "chart-failures"
      namespace = "kamp-aoty"
      metric    = "ChartFailures"
      dims      = tomap({ Environment = var.environment })
      stat      = "Sum"
      period    = 3600
      evals     = 1
      op        = "GreaterThanOrEqualToThreshold"
      threshold = 3
      missing   = "notBreaching"
    }
    # The chart queue's oldest request (AOTY-144; requests were async invokes, alarmed on AsyncEventAge
    # and AsyncEventsDropped, until then). One alarm for the two: the count stays flat.
    chart-backlog = {
      summary   = "A chart request has waited over 30 minutes in the chart queue."
      anchor    = "chart-backlog"
      namespace = "AWS/SQS"
      metric    = "ApproximateAgeOfOldestMessage"
      dims      = tomap({ QueueName = aws_sqs_queue.chart.name })
      stat      = "Maximum"
      period    = 900
      evals     = 1
      op        = "GreaterThanThreshold"
      threshold = 1800 # seconds: 30 min
      missing   = "notBreaching"
    }
  })

  # A for-filter rather than a conditional, so every branch has the same (map) type.
  simple_alarms = {
    for k, v in local.full_alarms : k => v
    if var.alarms == "full" || (var.alarms == "basic" && contains(keys(local.basic_alarms), k))
  }
}

resource "aws_cloudwatch_metric_alarm" "simple" {
  for_each = local.simple_alarms

  alarm_name          = "${local.prefix}-${each.key}"
  alarm_description   = "${each.value.summary} Runbook: ${local.runbook}#${each.value.anchor}"
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dims
  statistic           = each.value.stat
  period              = each.value.period
  evaluation_periods  = each.value.evals
  datapoints_to_alarm = each.value.evals
  comparison_operator = each.value.op
  threshold           = each.value.threshold
  treat_missing_data  = each.value.missing
  alarm_actions       = [local.alerts_topic_arn]
  ok_actions          = [local.alerts_topic_arn]
}
