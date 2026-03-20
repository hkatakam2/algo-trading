output "function_name" {
  description = "Name of the cross-region watchdog Lambda function"
  value       = aws_lambda_function.watchdog.function_name
}

output "function_arn" {
  description = "ARN of the cross-region watchdog Lambda function"
  value       = aws_lambda_function.watchdog.arn
}

output "secret_arn" {
  description = "ARN of the cross-region watchdog Secrets Manager secret"
  value       = aws_secretsmanager_secret.watchdog.arn
}

output "secret_name" {
  description = "Name of the cross-region watchdog Secrets Manager secret"
  value       = aws_secretsmanager_secret.watchdog.name
}

output "sns_topic_arn" {
  description = "ARN of the cross-region watchdog SNS alert topic"
  value       = aws_sns_topic.watchdog_alerts.arn
}

output "log_group_name" {
  description = "Name of the cross-region watchdog CloudWatch Log Group"
  value       = aws_cloudwatch_log_group.watchdog.name
}
