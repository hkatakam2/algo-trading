variable "name_prefix" {
  description = "Prefix for resource names"
  type        = string
}

variable "ec2_instance_id" {
  description = "ID of the EC2 instance to monitor"
  type        = string
}

variable "alb_arn_suffix" {
  description = "ARN suffix of the ALB (for CloudWatch metrics dimension)"
  type        = string
}

variable "target_group_arn_suffix" {
  description = "ARN suffix of the ALB target group (for CloudWatch metrics dimension)"
  type        = string
}

variable "rds_instance_identifier" {
  description = "Identifier of the RDS instance to monitor"
  type        = string
}

variable "alarm_email" {
  description = "Email address for CloudWatch alarm notifications (leave empty to skip)"
  type        = string
  default     = ""
}

variable "error_rate_threshold" {
  description = "Threshold for ALB 5xx error count alarm (per 5-minute period)"
  type        = number
  default     = 10
}

variable "app_error_rate_threshold" {
  description = "Threshold for application error count alarm (from JSON logs, per 5-minute period)"
  type        = number
  default     = 20
}
