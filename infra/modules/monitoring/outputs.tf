output "sns_topic_arn" {
  description = "ARN of the SNS alarm notification topic"
  value       = aws_sns_topic.alarms.arn
}

output "log_group_name" {
  description = "Name of the trading engine CloudWatch Log Group"
  value       = aws_cloudwatch_log_group.trading_engine.name
}

output "error_log_group_name" {
  description = "Name of the trading engine error CloudWatch Log Group"
  value       = aws_cloudwatch_log_group.trading_engine_errors.name
}

output "cloudwatch_agent_config_parameter" {
  description = "Name of the SSM parameter containing the CloudWatch agent config"
  value       = aws_ssm_parameter.cloudwatch_agent_config.name
}
