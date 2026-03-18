output "function_name" {
  description = "Name of the Lambda function"
  value       = aws_lambda_function.watchdog.function_name
}

output "function_arn" {
  description = "ARN of the Lambda function"
  value       = aws_lambda_function.watchdog.arn
}
