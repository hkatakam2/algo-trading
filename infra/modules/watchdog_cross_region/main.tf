terraform {
  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }
}

# --- Lambda Deployment Package ---

data "archive_file" "watchdog" {
  type        = "zip"
  source_dir  = "${path.module}/lambda_src"
  output_path = "${path.module}/watchdog_cross_region.zip"
}

# --- IAM Role for Lambda ---

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

resource "aws_iam_role" "watchdog" {
  name = "${var.name_prefix}-watchdog-xregion-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      }
    ]
  })

  tags = {
    Name = "${var.name_prefix}-watchdog-xregion-role"
  }
}

# Basic Lambda execution (CloudWatch Logs)
resource "aws_iam_role_policy_attachment" "lambda_basic" {
  role       = aws_iam_role.watchdog.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

# Secrets Manager — read watchdog credentials
resource "aws_iam_role_policy" "secrets_read" {
  name = "${var.name_prefix}-watchdog-xregion-secrets"
  role = aws_iam_role.watchdog.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "secretsmanager:GetSecretValue"
        ]
        Resource = aws_secretsmanager_secret.watchdog.arn
      }
    ]
  })
}

# SSM Parameter Store — read/write failure state
resource "aws_iam_role_policy" "ssm_state" {
  name = "${var.name_prefix}-watchdog-xregion-ssm"
  role = aws_iam_role.watchdog.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ssm:GetParameter",
          "ssm:PutParameter"
        ]
        Resource = aws_ssm_parameter.failure_count.arn
      }
    ]
  })
}

# SNS — publish watchdog alerts
resource "aws_iam_role_policy" "sns_publish" {
  name = "${var.name_prefix}-watchdog-xregion-sns"
  role = aws_iam_role.watchdog.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "sns:Publish"
        ]
        Resource = aws_sns_topic.watchdog_alerts.arn
      }
    ]
  })
}

# --- Secrets Manager (cross-region copy of watchdog credentials) ---

resource "aws_secretsmanager_secret" "watchdog" {
  name        = "${var.secret_prefix}/watchdog"
  description = "Alpaca API credentials for cross-region watchdog (emergency close only)"

  recovery_window_in_days = 7

  tags = {
    Name      = "${var.name_prefix}-watchdog-xregion-secret"
    Component = "watchdog"
  }
}

# --- SSM Parameter for failure state ---

resource "aws_ssm_parameter" "failure_count" {
  name        = "/${var.name_prefix}/watchdog/consecutive-failures"
  description = "Consecutive health check failure count for the watchdog Lambda"
  type        = "String"
  value       = "0"

  tags = {
    Name = "${var.name_prefix}-watchdog-failure-count"
  }

  lifecycle {
    ignore_changes = [value]
  }
}

# --- SNS Topic for Watchdog Alerts ---

resource "aws_sns_topic" "watchdog_alerts" {
  name = "${var.name_prefix}-watchdog-alerts"

  tags = {
    Name = "${var.name_prefix}-watchdog-alerts"
  }
}

resource "aws_sns_topic_subscription" "watchdog_email" {
  count = var.alarm_email != "" ? 1 : 0

  topic_arn = aws_sns_topic.watchdog_alerts.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# --- CloudWatch Log Group for Lambda ---

resource "aws_cloudwatch_log_group" "watchdog" {
  name              = "/aws/lambda/${var.name_prefix}-watchdog-xregion"
  retention_in_days = 30

  tags = {
    Name = "${var.name_prefix}-watchdog-xregion-logs"
  }
}

# --- Lambda Function ---

resource "aws_lambda_function" "watchdog" {
  function_name = "${var.name_prefix}-watchdog-xregion"
  description   = "Cross-region health monitor for the trading engine (us-west-2 -> us-east-1)"

  filename         = data.archive_file.watchdog.output_path
  source_code_hash = data.archive_file.watchdog.output_base64sha256
  handler          = "handler.lambda_handler"
  runtime          = "python3.12"
  timeout          = 60
  memory_size      = 256

  role = aws_iam_role.watchdog.arn

  # No VPC config — hits ALB over public internet (HTTPS)

  environment {
    variables = {
      HEALTH_CHECK_URL        = var.health_check_url
      AWS_SECRET_NAME         = aws_secretsmanager_secret.watchdog.name
      SNS_TOPIC_ARN           = aws_sns_topic.watchdog_alerts.arn
      FAILURE_THRESHOLD       = tostring(var.failure_threshold)
      EMERGENCY_CLOSE_ENABLED = tostring(var.emergency_close_enabled)
      ALPACA_PAPER            = tostring(var.alpaca_paper)
      STATE_PARAMETER_NAME    = aws_ssm_parameter.failure_count.name
    }
  }

  depends_on = [aws_cloudwatch_log_group.watchdog]

  tags = {
    Name = "${var.name_prefix}-watchdog-xregion"
  }
}

# --- CloudWatch Events Schedule ---

resource "aws_cloudwatch_event_rule" "watchdog" {
  name                = "${var.name_prefix}-watchdog-xregion-schedule"
  description         = "Triggers the cross-region watchdog Lambda on a schedule"
  schedule_expression = var.schedule
}

resource "aws_cloudwatch_event_target" "watchdog" {
  rule = aws_cloudwatch_event_rule.watchdog.name
  arn  = aws_lambda_function.watchdog.arn
}

resource "aws_lambda_permission" "watchdog_eventbridge" {
  statement_id  = "AllowEventBridgeInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.watchdog.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.watchdog.arn
}

# --- CloudWatch Alarms ---

# Alert if the watchdog Lambda itself is failing
resource "aws_cloudwatch_metric_alarm" "watchdog_errors" {
  alarm_name          = "${var.name_prefix}-watchdog-xregion-errors"
  alarm_description   = "Cross-region watchdog Lambda invocation errors (watchdog itself is broken)"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 300
  statistic           = "Sum"
  threshold           = 2
  treat_missing_data  = "notBreaching"

  dimensions = {
    FunctionName = aws_lambda_function.watchdog.function_name
  }

  alarm_actions = [aws_sns_topic.watchdog_alerts.arn]
  ok_actions    = [aws_sns_topic.watchdog_alerts.arn]

  tags = {
    Name = "${var.name_prefix}-watchdog-xregion-errors"
  }
}

# Alert if watchdog is not being invoked (schedule stopped working)
resource "aws_cloudwatch_metric_alarm" "watchdog_not_invoked" {
  alarm_name          = "${var.name_prefix}-watchdog-xregion-not-invoked"
  alarm_description   = "Cross-region watchdog Lambda has not been invoked — schedule may be broken"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 1
  metric_name         = "Invocations"
  namespace           = "AWS/Lambda"
  period              = 600
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    FunctionName = aws_lambda_function.watchdog.function_name
  }

  alarm_actions = [aws_sns_topic.watchdog_alerts.arn]
  ok_actions    = [aws_sns_topic.watchdog_alerts.arn]

  tags = {
    Name = "${var.name_prefix}-watchdog-xregion-not-invoked"
  }
}
