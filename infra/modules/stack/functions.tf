# Placeholder Lambdas. Terraform owns configuration (role, env vars, timeouts); CD owns the
# code (AOTY-17 deploys with `aws lambda update-function-code`). The placeholder zip is only
# used when a function is first created, hence ignore_changes on the code attributes.
# reserved = reserved concurrency (null = none). mb has var.mb_concurrency (AOTY-154): each run is
# one MusicBrainz client in its own container, so more than that wait instead of running alongside.
# The account quota is 1,000 since 2026-11-22; at 10, any reservation failed.

locals {
  functions = {
    # 1024 MB is ~0.58 vCPU (AOTY-174, user decision 2026-12-23): a group visit runs 4 members' DynamoDB
    # and SQS calls on threads, and botocore's per-call work wants CPU that 256 MB's ~0.145 vCPU lacked.
    api = { timeout = 30, memory = 1024, reserved = null }
    # One more than the event source mappings' maximum_concurrency together (AOTY-26; the history
    # queue's since AOTY-164): equal values let a stray direct invoke throttle a mapping, whose
    # throttled messages come back only after the 90-min visibility timeout and can reach the DLQ
    # with the users row never marked error. 5 by default, against the account's quota of 1,000.
    sync = { timeout = 900, memory = 512, reserved = var.sync_concurrency + var.history_concurrency + 1 }
    # 512: the release index's shard cache (AOTY-20) holds up to 128 parsed shards.
    mb = { timeout = 900, memory = 512, reserved = var.mb_concurrency }
    # Chart builder (AOTY-21): reserved 1 runs builds one at a time, so a build that read older
    # data can't overwrite a newer chart. 1769 MB is one full vCPU (Python uses one): a build is
    # CPU-bound on parsing BatchGetItem answers (a 21-member group reads ~31k albums items), and at
    # 512 MB's ~0.3 vCPU each group build took ~30 s on staging (2026-12-20). Memory used is ~180 MB.
    chart = { timeout = 300, memory = 1769, reserved = 1 }
    # The hourly check of kamp.fm (AOTY-27, uptime.tf): three small fetches.
    uptime = { timeout = 60, memory = 128, reserved = null }
    # Link preview cards (AOTY-91): Node, drawing the page's share card on @napi-rs/canvas. The chart
    # builder calls it synchronously, one build at a time, so reserved 1 never throttles it; 1024 MB
    # for Skia's speed. The rest take the Python defaults below.
    card = { timeout = 20, memory = 1024, reserved = 1, runtime = "nodejs22.x" }
  }
  # Every function's entry point is handler.handler: handler.py, or the card's handler.mjs.
  runtime_default = "python3.13"
  # The share links' short host (AOTY-84), as build_shell.py's rule: prod's base alone.
  short_host = var.base_path == "/toys/aoty/" ? "aoty.kamp.fm" : ""

  function_env = {
    AOTY_ENV = var.environment
    # The metric tier is the alarm tier (AOTY-171): common/emf.py declares only the metrics this env's
    # alarms read (full: ChartFailures, UptimeFailures; basic: UptimeFailures; none: nothing).
    AOTY_METRICS   = var.alarms
    BASE_PATH      = var.base_path
    SSM_PREFIX     = local.ssm_prefix
    USERS_TABLE    = aws_dynamodb_table.users.name
    ALBUMS_TABLE   = aws_dynamodb_table.albums.name
    GUARD_TABLE    = aws_dynamodb_table.guard.name
    GROUPS_TABLE   = aws_dynamodb_table.groups.name
    GROUP_WRITES   = tostring(var.group_writes)
    SITE_BUCKET    = aws_s3_bucket.site.bucket
    STORE_BUCKET   = aws_s3_bucket.store.bucket
    SYNC_QUEUE_URL = aws_sqs_queue.main["sync"].url
    MB_HOT_URL     = aws_sqs_queue.main["mb-hot"].url
    MB_COLD_URL    = aws_sqs_queue.main["mb-cold"].url
    MB_FUNCTION    = "${local.prefix}-mb"
    CARD_FUNCTION  = "${local.prefix}-card" # AOTY-91: the chart builder's preview cards
    # Past years' syncs (AOTY-164, common/syncq); unset, everything goes to SYNC_QUEUE_URL.
    SYNC_HISTORY_QUEUE_URL = aws_sqs_queue.main["sync-history"].url
    # AOTY-144: chart requests go through this FIFO queue, never an async invoke (common/chartq).
    CHART_QUEUE_URL = aws_sqs_queue.chart.url
    SHORT_HOST      = local.short_host # the card's printed link, as the page's
    SITE_PREFIX     = local.s3_key_prefix
    ENFORCE_ORIGIN  = tostring(var.enforce_origin)
    # For the status API's estimated wait (AOTY-26): syncs that run side by side.
    SYNC_CONCURRENCY = tostring(var.sync_concurrency)
    # Sign-in's callback host (AOTY-47): kamp.fm, or sandbox's own execute-api URL, since sandbox
    # isn't served through kamp.fm.
    PUBLIC_ORIGIN = var.cloudfront_distribution_arn != null ? "https://kamp.fm" : aws_apigatewayv2_api.http.api_endpoint
  }

  queue_consume = [
    "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility",
    "sqs:GetQueueAttributes",
  ]

  # What each function's flow needs (AOTY-18/19/22), on top of logs + SSM.
  function_statements = {
    api = [
      # Queue syncs (AOTY-22), and read the queue's depth for the status and the busy guard. Past years
      # go to the history queue (AOTY-164).
      {
        actions   = ["sqs:SendMessage", "sqs:GetQueueAttributes"]
        resources = [aws_sqs_queue.main["sync"].arn, aws_sqs_queue.main["sync-history"].arn]
      },
      # Chart requests (AOTY-144): restyles, a group's create, rebuild and delete, a user's create.
      { actions = ["sqs:SendMessage"], resources = [aws_sqs_queue.chart.arn] },
      {
        # BatchGetItem: a group's members' rows, for its ready count (AOTY-48).
        actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:BatchGetItem"]
        resources = [aws_dynamodb_table.users.arn]
      },
      {
        # Groups (AOTY-48). TransactWriteItems has no IAM action of its own: it authorizes as the
        # Put, Update, Delete and ConditionCheck it carries. BatchGetItem: the metas of the groups a
        # member is in (AOTY-49).
        actions = [
          "dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem",
          "dynamodb:DeleteItem", "dynamodb:ConditionCheckItem", "dynamodb:BatchGetItem",
        ]
        resources = [aws_dynamodb_table.groups.arn, "${aws_dynamodb_table.groups.arn}/index/*"]
      },
      {
        # The per-IP new-name limit, queue tickets and the measured wait (AOTY-26).
        actions   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        resources = [aws_dynamodb_table.guard.arn]
      },
      {
        # kamp.fm's origin secret (AOTY-26), and sign-in's session keys and Last.fm shared secret
        # (AOTY-47), which no other function may read; decrypting them is DecryptParams below.
        actions   = ["ssm:GetParameters"]
        resources = concat(local.origin_secret_arns, local.auth_param_arns)
      },
    ]
    sync = [
      {
        # Using up queue tickets and recording first-sync times (AOTY-26).
        actions   = ["dynamodb:UpdateItem"]
        resources = [aws_dynamodb_table.guard.arn]
      },
      # Both sync queues' mappings read with this role (the history queue's since AOTY-164).
      { actions = local.queue_consume, resources = [aws_sqs_queue.main["sync"].arn, aws_sqs_queue.main["sync-history"].arn] },
      {
        # The sync queues too: a sync out of time continues in a fresh message on its own queue (AOTY-46).
        # And the chart queue (AOTY-144): each year's sync asks for its charts there.
        actions = ["sqs:SendMessage"]
        resources = [
          aws_sqs_queue.main["mb-hot"].arn, aws_sqs_queue.main["mb-cold"].arn, aws_sqs_queue.main["sync"].arn,
          aws_sqs_queue.main["sync-history"].arn, aws_sqs_queue.chart.arn,
        ]
      },
      {
        actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
        resources = [aws_dynamodb_table.users.arn]
      },
      {
        actions   = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query"]
        resources = [aws_dynamodb_table.albums.arn]
      },
      {
        actions   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"]
        resources = [aws_s3_bucket.store.arn, "${aws_s3_bucket.store.arn}/*"]
      },
      {
        actions = ["lambda:InvokeFunction"]
        resources = [
          "arn:aws:lambda:${local.region}:${local.account}:function:${local.prefix}-mb",
        ]
      },
    ]
    mb = [
      {
        actions   = local.queue_consume
        resources = [aws_sqs_queue.main["mb-hot"].arn, aws_sqs_queue.main["mb-cold"].arn]
      },
      # Its pending pokes go to the chart queue (AOTY-144).
      { actions = ["sqs:SendMessage"], resources = [aws_sqs_queue.chart.arn] },
      {
        actions = [
          "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
          "dynamodb:BatchGetItem", "dynamodb:BatchWriteItem", "dynamodb:Query",
        ]
        resources = [aws_dynamodb_table.albums.arn]
      },
      {
        # The release index (AOTY-20): the manifest and shards, read only.
        actions   = ["s3:GetObject"]
        resources = ["${aws_s3_bucket.store.arn}/index/*"]
      },
    ]
    chart = [
      # Its requests' queue (AOTY-144), which the event source mapping below reads with this role.
      { actions = local.queue_consume, resources = [aws_sqs_queue.chart.arn] },
      {
        # The sync worker's stores and the builder's own files beside them. groups/* holds each group
        # chart's pending file (AOTY-132), and the beta's S3 group files (AOTY-50), which the code no
        # longer reads (AOTY-48 moved groups to the table).
        actions   = ["s3:GetObject"]
        resources = ["${aws_s3_bucket.store.arn}/users/*", "${aws_s3_bucket.store.arn}/groups/*"]
      },
      {
        # Its own files beside them: pending keys, the album.getInfo cover cache, and the user's
        # charts index (AOTY-119). The * spans "/", so per-year and since-release paths match too.
        actions = ["s3:PutObject"]
        resources = [
          "${aws_s3_bucket.store.arn}/users/*/chart_pending.json",
          "${aws_s3_bucket.store.arn}/users/*/chart_covers.json",
          "${aws_s3_bucket.store.arn}/users/*/charts.json",
          "${aws_s3_bucket.store.arn}/groups/*/chart_pending.json", # a group chart's (AOTY-132)
        ]
      },
      {
        # ListBucket makes a missing store a 404 (NoSuchKey) instead of a 403.
        actions   = ["s3:ListBucket"]
        resources = [aws_s3_bucket.store.arn]
      },
      {
        actions = ["s3:PutObject"]
        resources = [
          "${aws_s3_bucket.site.arn}/${local.s3_key_prefix}data/users/*",
          "${aws_s3_bucket.site.arn}/${local.s3_key_prefix}data/groups/*",
        ]
      },
      {
        # A theme restyle (AOTY-65, groups AOTY-76) reads a published chart.json to set its theme.
        # Only after a build (chart_built_at), so no ListBucket: a missing chart answers 403, which
        # the restyle treats as nothing to do.
        actions = ["s3:GetObject"]
        resources = [
          "${aws_s3_bucket.site.arn}/${local.s3_key_prefix}data/users/*",
          "${aws_s3_bucket.site.arn}/${local.s3_key_prefix}data/groups/*",
        ]
      },
      {
        # A deleted or renamed group's chart (AOTY-48): the builder removes it, so its single
        # concurrency orders the delete after any build that was in flight.
        actions   = ["s3:DeleteObject"]
        resources = ["${aws_s3_bucket.site.arn}/${local.s3_key_prefix}data/groups/*"]
      },
      {
        # Its link preview card (AOTY-91), drawn synchronously after each build and restyle.
        actions   = ["lambda:InvokeFunction"]
        resources = ["arn:aws:lambda:${local.region}:${local.account}:function:${local.prefix}-card"]
      },
      {
        actions   = ["dynamodb:BatchGetItem"]
        resources = [aws_dynamodb_table.albums.arn]
      },
      {
        # Groups (AOTY-48): a group's items, a member's groups (by_member), the build stamp, the
        # groups waiting on albums (the pending GSI, AOTY-132).
        actions   = ["dynamodb:Query", "dynamodb:UpdateItem"]
        resources = [aws_dynamodb_table.groups.arn, "${aws_dynamodb_table.groups.arn}/index/*"]
      },
      {
        actions   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        resources = [aws_dynamodb_table.users.arn]
      },
      {
        # The pending pass reads the sparse GSI of users waiting on albums (AOTY-127).
        actions   = ["dynamodb:Query"]
        resources = ["${aws_dynamodb_table.users.arn}/index/*"]
      },
    ]
    # Fetches kamp.fm over the internet; it touches nothing of the stack's (its SSM read is below).
    uptime = []
    # Writes the card the chart builder asks for, and nothing else (AOTY-91). It reads no S3: the
    # chart comes in the invoke. Covers come from Last.fm and the Cover Art Archive, over the internet.
    card = [
      {
        actions = ["s3:PutObject"]
        resources = [
          "${aws_s3_bucket.site.arn}/${local.s3_key_prefix}data/users/*/og.png",
          "${aws_s3_bucket.site.arn}/${local.s3_key_prefix}data/groups/*/og.png",
        ]
      },
    ]
  }

  # SSM names each function may read. uptime reads only its own: it has no use for the API key.
  # card reads none. A function with none gets no Params statement (an empty resource list is invalid).
  function_params = {
    for fn in keys(local.functions) : fn => (
      fn == "uptime" ? [local.ssm_params.uptime_user] : fn == "card" ? [] : values(local.ssm_params)
    )
  }
}

data "archive_file" "placeholder" {
  type        = "zip"
  source_file = "${path.module}/placeholder/handler.py"
  output_path = "${path.module}/build/placeholder.zip"
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fn" {
  for_each = local.functions

  name                 = "${local.prefix}-${each.key}"
  path                 = local.role_path
  assume_role_policy   = data.aws_iam_policy_document.lambda_trust.json
  permissions_boundary = local.boundary_arn
}

data "aws_iam_policy_document" "fn" {
  for_each = local.functions

  statement {
    sid       = "OwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.fn[each.key].arn}:*"]
  }
  # Only for a function that reads SSM (the card reads none, AOTY-91).
  dynamic "statement" {
    for_each = length(local.function_params[each.key]) > 0 ? [1] : []
    content {
      sid       = "Params"
      actions   = ["ssm:GetParameter", "ssm:GetParameters"]
      resources = [for name in local.function_params[each.key] : "arn:aws:ssm:${local.region}:${local.account}:parameter${name}"]
    }
  }
  dynamic "statement" {
    for_each = length(local.function_params[each.key]) > 0 ? [1] : []
    content {
      sid       = "DecryptParams"
      actions   = ["kms:Decrypt"]
      resources = ["*"]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["ssm.${local.region}.amazonaws.com"]
      }
    }
  }

  dynamic "statement" {
    for_each = local.function_statements[each.key]
    content {
      actions   = statement.value.actions
      resources = statement.value.resources
    }
  }
}

resource "aws_iam_role_policy" "fn" {
  for_each = local.functions
  name     = "runtime"
  role     = aws_iam_role.fn[each.key].id
  policy   = data.aws_iam_policy_document.fn[each.key].json
}

# Explicit so retention is set before the first invocation creates the group.
resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.prefix}-${each.key}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "fn" {
  for_each = local.functions

  function_name = "${local.prefix}-${each.key}"
  role          = aws_iam_role.fn[each.key].arn
  runtime       = try(each.value.runtime, local.runtime_default)
  architectures = ["arm64"] # ~20% cheaper; packaging must use aarch64 wheels (and the card's linux-arm64 canvas)
  handler       = "handler.handler"
  timeout       = each.value.timeout
  memory_size   = each.value.memory

  reserved_concurrent_executions = each.value.reserved == null ? -1 : each.value.reserved
  filename                       = data.archive_file.placeholder.output_path
  source_code_hash               = data.archive_file.placeholder.output_base64sha256

  environment {
    variables = local.function_env
  }

  lifecycle {
    ignore_changes = [filename, source_code_hash]
  }

  depends_on = [aws_cloudwatch_log_group.fn, aws_iam_role_policy.fn]
}

# mb is started by async invokes (sync's poke, the 5-minute schedule; never itself, AOTY-58).
# Throttled starts queue here, so a backlog's runs follow each other. While a run is
# going on every slot (mb_concurrency, AOTY-154), another start is throttled, and Lambda retries throttled events by itself until
# maximum_event_age, whatever maximum_retry_attempts says. Each retry finds the queues empty or
# drains them, so that's harmless; an hour bounds the pile-up, and the schedule covers any
# event that ages out. A run that errors isn't retried: its messages come back on their own.
# mb is the only function with an invoke config: the chart builder's (AOTY-21, AOTY-140) went with
# AOTY-145, since its requests come through the chart queue (AOTY-144).
resource "aws_lambda_function_event_invoke_config" "mb" {
  function_name                = aws_lambda_function.fn["mb"].function_name
  maximum_event_age_in_seconds = 3600
  maximum_retry_attempts       = 0
}

# The sync queue drives the sync worker (AOTY-18). One message per invocation; the handler
# reports failures per item. maximum_concurrency (var.sync_concurrency; 2 is the floor AWS
# allows) caps how many syncs run at once, and with them the aggregate Last.fm rate from syncs
# (0.5 s/call each) and the sync worker's spend (AOTY-26).
# Until CD deploys real code, the placeholder raises on SQS events, so no message is lost.
# The hard stop for syncs is disabling this mapping by hand (infra/README.md), so Terraform
# ignores `enabled`: an apply mustn't restart syncs mid-incident.
resource "aws_lambda_event_source_mapping" "sync" {
  event_source_arn        = aws_sqs_queue.main["sync"].arn
  function_name           = aws_lambda_function.fn["sync"].arn
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = var.sync_concurrency
  }

  lifecycle {
    ignore_changes = [enabled]
  }
}

# The history queue drives the same function (AOTY-164): past years' syncs, with their own workers so a
# since-release backlog never holds up a current-year sync. maximum_concurrency is
# var.history_concurrency (AWS's floor is 2, and it must not exceed the function's reserved concurrency,
# which is both mappings' caps + 1: AWS checks that only at apply time, so a change here gets a sandbox
# deploy first). History records pace Last.fm at 1.0 s (sync/handler.HISTORY_MIN_INTERVAL). The hard stop
# for history alone is disabling this mapping by hand (infra/README.md, "Hard stop for history"), so
# Terraform ignores `enabled`, as for sync's.
resource "aws_lambda_event_source_mapping" "sync_history" {
  event_source_arn        = aws_sqs_queue.main["sync-history"].arn
  function_name           = aws_lambda_function.fn["sync"].arn
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = var.history_concurrency
  }

  lifecycle {
    ignore_changes = [enabled]
  }

  depends_on = [aws_iam_role_policy.fn]
}

# The chart queue drives the chart builder (AOTY-144). One request per invocation; the handler reports a
# failure per item. No scaling_config: AWS refuses a maximum_concurrency above the function's reserved
# concurrency, and its floor is 2 (the first deploy failed on exactly that). Every request is in one
# message group, so FIFO delivers one at a time anyway: builds stay serial. Reserved concurrency stays 1
# (functions above), so a stray direct invoke is throttled, never run alongside a queued build. Rollback
# (infra/README.md, "Chart queue"): disable this mapping, then apply with the old code. Like sync's,
# Terraform ignores `enabled`.
resource "aws_lambda_event_source_mapping" "chart" {
  event_source_arn        = aws_sqs_queue.chart.arn
  function_name           = aws_lambda_function.fn["chart"].arn
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]

  lifecycle {
    ignore_changes = [enabled]
  }

  depends_on = [aws_iam_role_policy.fn]
}
