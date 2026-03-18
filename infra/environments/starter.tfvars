# Starter Tier — ~$30-50/month
# Everything runs on a single EC2 instance with Docker Compose.
# PostgreSQL and Redis run as containers alongside the trading app.
# Best for: paper trading, initial validation, budget-conscious deployment.
#
# Usage: terraform apply -var-file=environments/starter.tfvars

aws_region   = "us-east-1"
environment  = "starter"
project_name = "algo-trading"

# --- Compute ---
ec2_instance_type       = "t3.micro" # Free tier eligible (750 hrs/mo for 12 months)
ec2_volume_size         = 20         # Smaller volume — sufficient for Docker + app
ec2_in_public_subnet    = true       # Avoids NAT Gateway cost
ec2_detailed_monitoring = false      # Basic monitoring only (saves ~$3.50/mo)

# --- Networking ---
enable_nat_gateway = false # Not needed — EC2 is in public subnet

# --- Data Stores ---
enable_managed_db  = false # Use PostgreSQL in Docker on EC2
enable_elasticache = false # Use Redis in Docker on EC2

# --- Load Balancer ---
enable_alb = false # Access EC2 directly via public IP

# --- Watchdog ---
watchdog_schedule = "rate(5 minutes)" # Less frequent checks

# --- Unused in this tier but required ---
db_instance_class = "db.t3.micro"
cache_node_type   = "cache.t3.micro"
db_name           = "algo_trading"
db_username       = "algo_trading"
