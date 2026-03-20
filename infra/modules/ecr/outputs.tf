output "repository_url" {
  description = "URL of the ECR repository"
  value       = aws_ecr_repository.trading_engine.repository_url
}

output "repository_arn" {
  description = "ARN of the ECR repository"
  value       = aws_ecr_repository.trading_engine.arn
}

output "registry_id" {
  description = "Registry ID (AWS account ID)"
  value       = aws_ecr_repository.trading_engine.registry_id
}
