variable "name_prefix" {
  description = "Prefix for resource names"
  type        = string
}

variable "aws_region" {
  description = "AWS region"
  type        = string
}

variable "github_repository" {
  description = "GitHub repository in owner/repo format (e.g., myuser/algo-trading)"
  type        = string
}

variable "ecr_repository_arn" {
  description = "ARN of the ECR repository for image push/pull permissions"
  type        = string
}

variable "ec2_instance_id" {
  description = "EC2 instance ID for SSM deployment commands"
  type        = string
}
