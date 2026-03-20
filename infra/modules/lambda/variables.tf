variable "name_prefix" {
  description = "Prefix for resource names"
  type        = string
}

variable "subnet_ids" {
  description = "IDs of the private subnets for Lambda VPC config"
  type        = list(string)
}

variable "security_group_id" {
  description = "ID of the Lambda security group"
  type        = string
}

variable "schedule" {
  description = "CloudWatch Events schedule expression"
  type        = string
}

variable "iam_role_arn" {
  description = "ARN of the Lambda execution role"
  type        = string
}

variable "aws_secret_name" {
  description = "Name of the Secrets Manager secret for watchdog credentials"
  type        = string
  default     = "algo-trading/watchdog"
}
