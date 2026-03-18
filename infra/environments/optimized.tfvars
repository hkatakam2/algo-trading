# Optimized Tier — ~$80-120/month
# Managed RDS (Single-AZ) and ElastiCache, but no NAT Gateway.
# EC2 in public subnet with ALB for proper HTTPS termination.
# Best for: live trading with small position sizes, proving the system works.
#
# Usage: terraform apply -var-file=environments/optimized.tfvars

aws_region   = "us-east-1"
environment  = "optimized"
project_name = "algo-trading"

# --- Compute ---
ec2_instance_type       = "t3.medium" # 2 vCPU, 4 GB — burstable, good for moderate load
ec2_volume_size         = 30
ec2_in_public_subnet    = true # Still avoids NAT Gateway
ec2_detailed_monitoring = false

# --- Networking ---
enable_nat_gateway = false

# --- Data Stores ---
enable_managed_db          = true
db_instance_class          = "db.t3.micro" # Free tier eligible (750 hrs/mo for 12 months)
db_multi_az                = false         # Single-AZ saves ~$75-100/mo
db_performance_insights    = false
db_allocated_storage       = 20
db_max_allocated_storage   = 50
db_backup_retention_period = 7
db_name                    = "algo_trading"
db_username                = "algo_trading"

enable_elasticache = true
cache_node_type    = "cache.t3.micro"

# --- Load Balancer ---
enable_alb = true

# --- Watchdog ---
watchdog_schedule = "rate(5 minutes)"
