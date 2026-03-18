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

variable "watchdog_schedule" {
  description = "CloudWatch Events schedule expression for watchdog"
  type        = string
  default     = "rate(1 minute)"
}

# --- Deployment Tier Controls ---
# These variables control which optional infrastructure components are created.
# Use the starter/optimized/production .tfvars files to set these.

variable "enable_nat_gateway" {
  description = "Whether to create a NAT Gateway (required if EC2 is in a private subnet)"
  type        = bool
  default     = true
}

variable "enable_alb" {
  description = "Whether to create an Application Load Balancer"
  type        = bool
  default     = true
}

variable "enable_elasticache" {
  description = "Whether to create an ElastiCache Redis cluster (if false, use Redis in Docker on EC2)"
  type        = bool
  default     = true
}

variable "enable_managed_db" {
  description = "Whether to create an RDS instance (if false, use PostgreSQL in Docker on EC2)"
  type        = bool
  default     = true
}

variable "db_multi_az" {
  description = "Whether the RDS instance should be Multi-AZ"
  type        = bool
  default     = true
}

variable "db_performance_insights" {
  description = "Whether to enable RDS Performance Insights"
  type        = bool
  default     = true
}

variable "db_allocated_storage" {
  description = "Initial allocated storage for RDS (GB)"
  type        = number
  default     = 50
}

variable "db_max_allocated_storage" {
  description = "Maximum allocated storage for RDS auto-scaling (GB)"
  type        = number
  default     = 200
}

variable "db_backup_retention_period" {
  description = "Number of days to retain RDS backups"
  type        = number
  default     = 14
}

variable "ec2_volume_size" {
  description = "Root volume size for EC2 instance (GB)"
  type        = number
  default     = 50
}

variable "ec2_in_public_subnet" {
  description = "Whether to place EC2 in a public subnet (avoids NAT Gateway cost)"
  type        = bool
  default     = false
}

variable "ec2_detailed_monitoring" {
  description = "Whether to enable detailed CloudWatch monitoring for EC2"
  type        = bool
  default     = true
}
