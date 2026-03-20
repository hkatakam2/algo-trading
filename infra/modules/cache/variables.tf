variable "name_prefix" {
  description = "Prefix for resource names"
  type        = string
}

variable "subnet_ids" {
  description = "IDs of the private subnets"
  type        = list(string)
}

variable "security_group_id" {
  description = "ID of the Redis security group"
  type        = string
}

variable "node_type" {
  description = "ElastiCache node type"
  type        = string
}

variable "auth_token" {
  description = "AUTH token for Redis (required when transit encryption is enabled)"
  type        = string
  sensitive   = true
}
