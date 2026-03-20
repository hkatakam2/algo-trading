variable "name_prefix" {
  description = "Prefix for resource names (tags)"
  type        = string
}

variable "secret_prefix" {
  description = "Prefix path for secrets in Secrets Manager (e.g., algo-trading)"
  type        = string
  default     = "algo-trading"
}
