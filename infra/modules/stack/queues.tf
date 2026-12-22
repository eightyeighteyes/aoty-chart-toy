# sync: FIFO, message group = username, so one user never has two syncs running at once.
# sync-history (AOTY-164): the same for past years (lambdas/common/syncq.py), with its own mapping and
# workers (functions.tf), so a since-release backlog never holds up a current-year sync. FIFO has no
# priority; a second queue is the only way to let newer work past older. A user can have one sync on
# each queue at once.
# mb-hot / mb-cold: albums users are waiting on vs the long tail; the mb Lambda polls them
# itself (hot first), so they have no event source mapping. The sync queue's mapping is in
# functions.tf (AOTY-18). Their visibility is the mb function's timeout: a received batch is
# finished or released within one run, and a run that dies returns it after that.

locals {
  queues = {
    sync = {
      fifo = true
      # AWS guidance for an SQS event source: 6 x the function timeout.
      visibility = 6 * local.functions.sync.timeout
    }
    sync-history = {
      fifo       = true
      visibility = 6 * local.functions.sync.timeout
    }
    mb-hot = {
      fifo       = false
      visibility = local.functions.mb.timeout
    }
    mb-cold = {
      fifo       = false
      visibility = local.functions.mb.timeout
    }
  }
}

resource "aws_sqs_queue" "dlq" {
  for_each = local.queues

  name                        = each.value.fifo ? "${local.prefix}-${each.key}-dlq.fifo" : "${local.prefix}-${each.key}-dlq"
  fifo_queue                  = each.value.fifo ? true : null
  content_based_deduplication = each.value.fifo ? true : null
  message_retention_seconds   = 1209600 # 14 days: time to notice and redrive
  sqs_managed_sse_enabled     = true
}

resource "aws_sqs_queue" "main" {
  for_each = local.queues

  name                        = each.value.fifo ? "${local.prefix}-${each.key}.fifo" : "${local.prefix}-${each.key}"
  fifo_queue                  = each.value.fifo ? true : null
  content_based_deduplication = each.value.fifo ? true : null
  visibility_timeout_seconds  = each.value.visibility
  receive_wait_time_seconds   = 20 # long polling: fewer empty receives
  sqs_managed_sse_enabled     = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq[each.key].arn
    maxReceiveCount     = 5
  })
}

# Separate resource: putting this on the DLQ itself would be a dependency cycle.
resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  for_each  = local.queues
  queue_url = aws_sqs_queue.dlq[each.key].id

  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.main[each.key].arn]
  })
}

# The chart builder's requests (AOTY-144): sync, mb, the api, the 10-minute schedule and rebuild_charts
# send here instead of async-invoking the chart Lambda, whose concurrency 1 throttled every request
# that arrived during a run into growing back-off (staging 2026-12-19: ~22-minute waits while the
# builder was a third busy). FIFO with every request in one message group ("charts") delivers them one
# at a time, so builds stay strictly serial, as concurrency 1 kept them, and nothing is throttled.
# Senders set their own deduplication id (common/chartq): identical bodies are real requests. Content
# dedup is on only because the Scheduler can't set an id; its pending pass every 10 minutes is the one
# sender it applies to. Visibility is the function's timeout plus a margin: a crashed run blocks the one
# group for at most that, once; a second failure sends the request to the DLQ.
resource "aws_sqs_queue" "chart_dlq_fifo" {
  name                        = "${local.prefix}-chart-fifo-dlq.fifo"
  fifo_queue                  = true
  content_based_deduplication = true
  message_retention_seconds   = 1209600 # 14 days: time to notice and redrive
  sqs_managed_sse_enabled     = true
}

resource "aws_sqs_queue" "chart" {
  name                        = "${local.prefix}-chart.fifo"
  fifo_queue                  = true
  content_based_deduplication = true
  visibility_timeout_seconds  = local.functions.chart.timeout + 30
  receive_wait_time_seconds   = 20
  sqs_managed_sse_enabled     = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.chart_dlq_fifo.arn
    maxReceiveCount     = 2
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "chart_dlq_fifo" {
  queue_url = aws_sqs_queue.chart_dlq_fifo.id

  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.chart.arn]
  })
}
