output "vpc_id" {
  description = "ID of the VPC"
  value       = module.vpc.vpc_id
}

output "alb_dns_name" {
  description = "DNS name of the Application Load Balancer"
  value       = module.load_balancer.alb_dns_name
}

output "rds_endpoint" {
  description = "Endpoint of the RDS PostgreSQL instance"
  value       = module.database.endpoint
}

output "redis_endpoint" {
  description = "Endpoint of the ElastiCache Redis cluster"
  value       = module.cache.endpoint
}

output "ec2_instance_id" {
  description = "ID of the trading engine EC2 instance"
  value       = module.compute.instance_id
}

output "s3_bucket_name" {
  description = "Name of the S3 bucket for logs and backups"
  value       = module.s3.bucket_name
}

output "watchdog_function_name" {
  description = "Name of the watchdog Lambda function"
  value       = module.lambda.function_name
}

output "trading_engine_secret_arn" {
  description = "ARN of the trading engine Secrets Manager secret"
  value       = module.secrets.trading_engine_secret_arn
}

output "watchdog_secret_arn" {
  description = "ARN of the watchdog Secrets Manager secret"
  value       = module.secrets.watchdog_secret_arn
}

output "ecr_repository_url" {
  description = "URL of the ECR repository for Docker images"
  value       = module.ecr.repository_url
}

output "github_ci_role_arn" {
  description = "ARN of the GitHub Actions CI role (configure as GitHub secret)"
  value       = module.cicd.github_ci_role_arn
}

output "github_deploy_role_arn" {
  description = "ARN of the GitHub Actions deploy role (configure as GitHub secret)"
  value       = module.cicd.github_deploy_role_arn
}

output "sns_alarm_topic_arn" {
  description = "ARN of the SNS topic for CloudWatch alarm notifications"
  value       = module.monitoring.sns_topic_arn
}

output "watchdog_xregion_function_name" {
  description = "Name of the cross-region watchdog Lambda function (us-west-2)"
  value       = module.watchdog_cross_region.function_name
}

output "watchdog_xregion_secret_arn" {
  description = "ARN of the cross-region watchdog Secrets Manager secret (us-west-2)"
  value       = module.watchdog_cross_region.secret_arn
}

output "watchdog_xregion_sns_topic_arn" {
  description = "ARN of the cross-region watchdog SNS alert topic (us-west-2)"
  value       = module.watchdog_cross_region.sns_topic_arn
}

output "cloudwatch_log_group" {
  description = "Name of the trading engine CloudWatch Log Group"
  value       = module.monitoring.log_group_name
}
