terraform {
  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

# --- SNS Topic for Alarm Notifications ---

resource "aws_sns_topic" "alarms" {
  name = "${var.name_prefix}-alarms"

  tags = {
    Name = "${var.name_prefix}-alarms"
  }
}

resource "aws_sns_topic_subscription" "alarm_email" {
  count = var.alarm_email != "" ? 1 : 0

  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# --- CloudWatch Log Groups ---

resource "aws_cloudwatch_log_group" "trading_engine" {
  name              = "/algo-trading/${var.name_prefix}/trading-engine"
  retention_in_days = 30

  tags = {
    Name = "${var.name_prefix}-trading-engine-logs"
  }
}

resource "aws_cloudwatch_log_group" "trading_engine_errors" {
  name              = "/algo-trading/${var.name_prefix}/trading-engine/errors"
  retention_in_days = 90

  tags = {
    Name = "${var.name_prefix}-trading-engine-error-logs"
  }
}

# --- EC2 Health Check Alarm ---

resource "aws_cloudwatch_metric_alarm" "ec2_status_check" {
  alarm_name          = "${var.name_prefix}-ec2-status-check-failed"
  alarm_description   = "EC2 instance status check failed (system or instance)"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "StatusCheckFailed"
  namespace           = "AWS/EC2"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  treat_missing_data  = "breaching"

  dimensions = {
    InstanceId = var.ec2_instance_id
  }

  alarm_actions = [aws_sns_topic.alarms.arn]
  ok_actions    = [aws_sns_topic.alarms.arn]

  tags = {
    Name = "${var.name_prefix}-ec2-status-check"
  }
}

# --- EC2 CPU Utilization > 80% ---

resource "aws_cloudwatch_metric_alarm" "ec2_cpu_high" {
  alarm_name          = "${var.name_prefix}-ec2-cpu-high"
  alarm_description   = "EC2 CPU utilization exceeded 80%"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 3
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  period              = 300
  statistic           = "Average"
  threshold           = 80
  treat_missing_data  = "breaching"

  dimensions = {
    InstanceId = var.ec2_instance_id
  }

  alarm_actions = [aws_sns_topic.alarms.arn]
  ok_actions    = [aws_sns_topic.alarms.arn]

  tags = {
    Name = "${var.name_prefix}-ec2-cpu-high"
  }
}

# --- EC2 Disk Utilization > 80% (CW Agent custom metric) ---

resource "aws_cloudwatch_metric_alarm" "ec2_disk_high" {
  alarm_name          = "${var.name_prefix}-ec2-disk-high"
  alarm_description   = "EC2 root disk utilization exceeded 80%"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "disk_used_percent"
  namespace           = "CWAgent"
  period              = 300
  statistic           = "Maximum"
  threshold           = 80
  treat_missing_data  = "missing"

  dimensions = {
    InstanceId = var.ec2_instance_id
    path       = "/"
    device     = "nvme0n1p1"
    fstype     = "xfs"
  }

  alarm_actions = [aws_sns_topic.alarms.arn]
  ok_actions    = [aws_sns_topic.alarms.arn]

  tags = {
    Name = "${var.name_prefix}-ec2-disk-high"
  }
}

# --- EC2 Memory Utilization > 80% (CW Agent custom metric) ---

resource "aws_cloudwatch_metric_alarm" "ec2_memory_high" {
  alarm_name          = "${var.name_prefix}-ec2-memory-high"
  alarm_description   = "EC2 memory utilization exceeded 80%"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 3
  metric_name         = "mem_used_percent"
  namespace           = "CWAgent"
  period              = 300
  statistic           = "Average"
  threshold           = 80
  treat_missing_data  = "missing"

  dimensions = {
    InstanceId = var.ec2_instance_id
  }

  alarm_actions = [aws_sns_topic.alarms.arn]
  ok_actions    = [aws_sns_topic.alarms.arn]

  tags = {
    Name = "${var.name_prefix}-ec2-memory-high"
  }
}

# --- Application Error Rate (ALB 5xx) ---

resource "aws_cloudwatch_metric_alarm" "alb_5xx_rate" {
  alarm_name          = "${var.name_prefix}-alb-5xx-high"
  alarm_description   = "ALB target 5xx error count exceeded threshold"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "HTTPCode_Target_5XX_Count"
  namespace           = "AWS/ApplicationELB"
  period              = 300
  statistic           = "Sum"
  threshold           = var.error_rate_threshold
  treat_missing_data  = "notBreaching"

  dimensions = {
    LoadBalancer = var.alb_arn_suffix
    TargetGroup  = var.target_group_arn_suffix
  }

  alarm_actions = [aws_sns_topic.alarms.arn]
  ok_actions    = [aws_sns_topic.alarms.arn]

  tags = {
    Name = "${var.name_prefix}-alb-5xx-high"
  }
}

# --- Application Error Log Metric Filter ---

resource "aws_cloudwatch_log_metric_filter" "app_errors" {
  name           = "${var.name_prefix}-app-error-count"
  log_group_name = aws_cloudwatch_log_group.trading_engine.name
  pattern        = "{ $.level = \"ERROR\" }"

  metric_transformation {
    name          = "ApplicationErrorCount"
    namespace     = "${var.name_prefix}/Application"
    value         = "1"
    default_value = "0"
  }
}

resource "aws_cloudwatch_metric_alarm" "app_error_rate" {
  alarm_name          = "${var.name_prefix}-app-error-rate-high"
  alarm_description   = "Application error rate exceeded threshold (from JSON logs)"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "ApplicationErrorCount"
  namespace           = "${var.name_prefix}/Application"
  period              = 300
  statistic           = "Sum"
  threshold           = var.app_error_rate_threshold
  treat_missing_data  = "notBreaching"

  alarm_actions = [aws_sns_topic.alarms.arn]
  ok_actions    = [aws_sns_topic.alarms.arn]

  tags = {
    Name = "${var.name_prefix}-app-error-rate-high"
  }
}

# --- RDS Alarms ---

resource "aws_cloudwatch_metric_alarm" "rds_cpu_high" {
  alarm_name          = "${var.name_prefix}-rds-cpu-high"
  alarm_description   = "RDS CPU utilization exceeded 80%"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 3
  metric_name         = "CPUUtilization"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 80
  treat_missing_data  = "missing"

  dimensions = {
    DBInstanceIdentifier = var.rds_instance_identifier
  }

  alarm_actions = [aws_sns_topic.alarms.arn]
  ok_actions    = [aws_sns_topic.alarms.arn]

  tags = {
    Name = "${var.name_prefix}-rds-cpu-high"
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_free_storage_low" {
  alarm_name          = "${var.name_prefix}-rds-free-storage-low"
  alarm_description   = "RDS free storage space below 5GB"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "FreeStorageSpace"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Minimum"
  threshold           = 5368709120 # 5GB in bytes
  treat_missing_data  = "missing"

  dimensions = {
    DBInstanceIdentifier = var.rds_instance_identifier
  }

  alarm_actions = [aws_sns_topic.alarms.arn]
  ok_actions    = [aws_sns_topic.alarms.arn]

  tags = {
    Name = "${var.name_prefix}-rds-free-storage-low"
  }
}

# --- CloudWatch Agent Configuration (SSM Parameter) ---

resource "aws_ssm_parameter" "cloudwatch_agent_config" {
  name = "/${var.name_prefix}/cloudwatch-agent/config"
  type = "String"

  value = jsonencode({
    agent = {
      metrics_collection_interval = 60
      logfile                     = "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log"
    }
    metrics = {
      namespace = "CWAgent"
      metrics_collected = {
        disk = {
          measurement                 = ["used_percent"]
          metrics_collection_interval = 60
          resources                   = ["*"]
          ignore_file_system_types    = ["sysfs", "devtmpfs", "tmpfs", "overlay"]
        }
        mem = {
          measurement                 = ["used_percent"]
          metrics_collection_interval = 60
        }
      }
      append_dimensions = {
        InstanceId = "$${aws:InstanceId}"
      }
    }
    logs = {
      logs_collected = {
        files = {
          collect_list = [
            {
              file_path        = "/var/log/algo-trading/trading-engine.log"
              log_group_name   = aws_cloudwatch_log_group.trading_engine.name
              log_stream_name  = "{instance_id}/trading-engine"
              timestamp_format = "%Y-%m-%dT%H:%M:%S"
              timezone         = "UTC"
            },
            {
              file_path        = "/var/log/algo-trading/trading-engine-error.log"
              log_group_name   = aws_cloudwatch_log_group.trading_engine_errors.name
              log_stream_name  = "{instance_id}/trading-engine-errors"
              timestamp_format = "%Y-%m-%dT%H:%M:%S"
              timezone         = "UTC"
            }
          ]
        }
      }
      log_agent = {
        debug = false
      }
    }
  })

  tags = {
    Name = "${var.name_prefix}-cloudwatch-agent-config"
  }
}
