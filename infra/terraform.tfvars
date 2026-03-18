# Default variable values for algo-trading infrastructure
# Override these for your specific deployment

aws_region   = "us-east-1"
environment  = "production"
project_name = "algo-trading"

vpc_cidr          = "10.0.0.0/16"
ec2_instance_type = "c5.large"
db_instance_class = "db.t3.medium"
cache_node_type   = "cache.t3.micro"

db_name     = "algo_trading"
db_username = "algo_trading"

# SSH access — leave empty to disable SSH
# allowed_ssh_cidrs = ["YOUR_IP/32"]

# Watchdog runs every minute during market hours
watchdog_schedule = "rate(1 minute)"
