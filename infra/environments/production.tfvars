# Production Tier — ~$300-450/month
# Full high-availability setup: Multi-AZ RDS, NAT Gateway, ALB, private subnet.
# Best for: live trading with meaningful capital, when reliability justifies the cost.
#
# Usage: terraform apply -var-file=environments/production.tfvars

aws_region   = "us-east-1"
environment  = "production"
project_name = "algo-trading"

# --- Compute ---
ec2_instance_type       = "c5.large" # Compute-optimized: 2 vCPU, 4 GB, dedicated CPU
ec2_volume_size         = 50
ec2_in_public_subnet    = false # Private subnet for security
ec2_detailed_monitoring = true

# --- Networking ---
enable_nat_gateway = true # Required for private subnet internet access

# --- Data Stores ---
enable_managed_db          = true
db_instance_class          = "db.t3.medium"
db_multi_az                = true # Automatic failover
db_performance_insights    = true
db_allocated_storage       = 50
db_max_allocated_storage   = 200
db_backup_retention_period = 14
db_name                    = "algo_trading"
db_username                = "algo_trading"

enable_elasticache = true
cache_node_type    = "cache.t3.micro"

# --- Load Balancer ---
enable_alb = true

# --- Watchdog ---
watchdog_schedule = "rate(1 minute)"
