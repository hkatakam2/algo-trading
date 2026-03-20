output "trading_engine_secret_arn" {
  description = "ARN of the trading engine Secrets Manager secret"
  value       = aws_secretsmanager_secret.trading_engine.arn
}

output "watchdog_secret_arn" {
  description = "ARN of the watchdog Secrets Manager secret"
  value       = aws_secretsmanager_secret.watchdog.arn
}

output "trading_engine_secret_name" {
  description = "Name of the trading engine secret"
  value       = aws_secretsmanager_secret.trading_engine.name
}

output "watchdog_secret_name" {
  description = "Name of the watchdog secret"
  value       = aws_secretsmanager_secret.watchdog.name
}
