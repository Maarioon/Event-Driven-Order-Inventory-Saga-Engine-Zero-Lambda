provider "aws" {
  region = var.region
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "alert_email" {
  type    = string
  default = "oncall@example.com"
}

locals {
  consumers = toset(["inventory", "billing"])
  events = {
    inventory = ["OrderPlaced", "PaymentFailed"]
    billing   = ["InventoryReserved"]
  }
}

resource "aws_cloudwatch_event_bus" "saga" {
  name = "order-saga"
}

resource "aws_sqs_queue" "dlq" {
  for_each                  = local.consumers
  name                      = "${each.key}-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "q" {
  for_each                   = local.consumers
  name                       = "${each.key}-queue"
  visibility_timeout_seconds = 60
  sqs_managed_sse_enabled    = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq[each.key].arn
    maxReceiveCount     = 3
  })
}

resource "aws_cloudwatch_event_rule" "route" {
  for_each       = local.consumers
  name           = "route-to-${each.key}"
  event_bus_name = aws_cloudwatch_event_bus.saga.name
  event_pattern  = jsonencode({ "detail-type" = local.events[each.key] })
}

resource "aws_cloudwatch_event_target" "to_queue" {
  for_each       = local.consumers
  rule           = aws_cloudwatch_event_rule.route[each.key].name
  event_bus_name = aws_cloudwatch_event_bus.saga.name
  arn            = aws_sqs_queue.q[each.key].arn
}

data "aws_iam_policy_document" "allow_eventbridge" {
  for_each = local.consumers
  statement {
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.q[each.key].arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_cloudwatch_event_rule.route[each.key].arn]
    }
  }
}

resource "aws_sqs_queue_policy" "q" {
  for_each  = local.consumers
  queue_url = aws_sqs_queue.q[each.key].id
  policy    = data.aws_iam_policy_document.allow_eventbridge[each.key].json
}

resource "aws_sns_topic" "oncall" {
  name = "saga-oncall"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.oncall.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_metric_alarm" "dlq" {
  for_each            = local.consumers
  alarm_name          = "${each.key}-dlq-not-empty"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.dlq[each.key].name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  alarm_actions       = [aws_sns_topic.oncall.arn]
}

resource "aws_dynamodb_table" "orders" {
  name         = "orders"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "order_id"
  attribute {
    name = "order_id"
    type = "S"
  }
  point_in_time_recovery {
    enabled = true
  }
  server_side_encryption {
    enabled = true
  }
}
