output "vpc_id" {
  description = "ID of the VPC"
  value       = module.vpc.vpc_id
}

output "alb_dns_name" {
  description = "DNS name of the Application Load Balancer"
  value       = var.enable_alb ? module.load_balancer[0].alb_dns_name : null
}

output "rds_endpoint" {
  description = "Endpoint of the RDS PostgreSQL instance"
  value       = var.enable_managed_db ? module.database[0].endpoint : null
}

output "redis_endpoint" {
  description = "Endpoint of the ElastiCache Redis cluster"
  value       = var.enable_elasticache ? module.cache[0].endpoint : null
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

output "deployment_tier" {
  description = "Summary of the active deployment tier"
  value = {
    ec2_instance_type = var.ec2_instance_type
    ec2_subnet        = var.ec2_in_public_subnet ? "public" : "private"
    managed_db        = var.enable_managed_db
    db_multi_az       = var.enable_managed_db ? var.db_multi_az : null
    elasticache       = var.enable_elasticache
    nat_gateway       = var.enable_nat_gateway
    alb               = var.enable_alb
  }
}
