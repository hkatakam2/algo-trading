variable "name_prefix" {
  description = "Prefix for resource names"
  type        = string
}

variable "secret_prefix" {
  description = "Prefix for Secrets Manager secret names"
  type        = string
  default     = "algo-trading"
}

variable "health_check_url" {
  description = "HTTPS URL of the trading engine health endpoint (via ALB)"
  type        = string
}

variable "schedule" {
  description = "CloudWatch Events schedule expression for the watchdog"
  type        = string
  default     = "rate(1 minute)"
}

variable "failure_threshold" {
  description = "Consecutive failures before triggering emergency actions"
  type        = number
  default     = 3
}

variable "emergency_close_enabled" {
  description = "Enable Alpaca emergency close on threshold breach"
  type        = bool
  default     = false
}

variable "alpaca_paper" {
  description = "Use Alpaca paper trading API (true) or live API (false)"
  type        = bool
  default     = true
}

variable "alarm_email" {
  description = "Email address for watchdog alert notifications (leave empty to skip)"
  type        = string
  default     = ""
}
