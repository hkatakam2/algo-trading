variable "aws_region" {
  description = "AWS region for all resources"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Environment name (e.g., production, staging)"
  type        = string
  default     = "production"
}

variable "project_name" {
  description = "Project name used for resource naming"
  type        = string
  default     = "algo-trading"
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "ec2_instance_type" {
  description = "EC2 instance type for the trading engine"
  type        = string
  default     = "c5.large"
}

variable "ec2_key_pair_name" {
  description = "Name of the EC2 key pair for SSH access"
  type        = string
  default     = ""
}

variable "db_instance_class" {
  description = "RDS instance class"
  type        = string
  default     = "db.t3.medium"
}

variable "db_name" {
  description = "Name of the PostgreSQL database"
  type        = string
  default     = "algo_trading"
}

variable "db_username" {
  description = "Master username for the RDS instance"
  type        = string
  default     = "algo_trading"
}

variable "cache_node_type" {
  description = "ElastiCache node type"
  type        = string
  default     = "cache.t3.micro"
}

variable "allowed_ssh_cidrs" {
  description = "CIDR blocks allowed to SSH into the EC2 instance (via bastion)"
  type        = list(string)
  default     = []
}

variable "acm_certificate_arn" {
  description = "ARN of the ACM certificate for HTTPS on the ALB"
  type        = string
}

variable "redis_auth_token" {
  description = "AUTH token for ElastiCache Redis (required for in-transit encryption)"
  type        = string
  sensitive   = true
}

variable "watchdog_schedule" {
  description = "CloudWatch Events schedule expression for watchdog"
  type        = string
  default     = "rate(1 minute)"
}

variable "watchdog_region" {
  description = "AWS region for the cross-region watchdog Lambda (should differ from aws_region)"
  type        = string
  default     = "us-west-2"
}

variable "watchdog_health_check_url" {
  description = "HTTPS URL of the trading engine health endpoint for cross-region watchdog (via ALB)"
  type        = string
  default     = ""
}

variable "watchdog_emergency_close_enabled" {
  description = "Enable Alpaca emergency close when watchdog detects engine failure"
  type        = bool
  default     = false
}

variable "github_repository" {
  description = "GitHub repository in owner/repo format for OIDC federation"
  type        = string
}

variable "alarm_email" {
  description = "Email address for CloudWatch alarm notifications (leave empty to skip)"
  type        = string
  default     = ""
}
