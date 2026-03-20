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

data "archive_file" "watchdog" {
  type        = "zip"
  source_dir  = "${path.module}/watchdog_src"
  output_path = "${path.module}/watchdog.zip"
}

resource "aws_lambda_function" "watchdog" {
  function_name = "${var.name_prefix}-watchdog"
  description   = "Independent health monitor for the trading system"

  filename         = data.archive_file.watchdog.output_path
  source_code_hash = data.archive_file.watchdog.output_base64sha256
  handler          = "handler.lambda_handler"
  runtime          = "python3.12"
  timeout          = 60
  memory_size      = 256

  role = var.iam_role_arn

  vpc_config {
    subnet_ids         = var.subnet_ids
    security_group_ids = [var.security_group_id]
  }

  environment {
    variables = {
      ENVIRONMENT      = "production"
      SECRETS_PROVIDER = "aws"
      AWS_SECRET_NAME  = var.aws_secret_name
    }
  }

  tags = {
    Name = "${var.name_prefix}-watchdog"
  }
}

# CloudWatch Events rule to trigger watchdog on schedule
resource "aws_cloudwatch_event_rule" "watchdog" {
  name                = "${var.name_prefix}-watchdog-schedule"
  description         = "Triggers the watchdog Lambda on a schedule"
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
