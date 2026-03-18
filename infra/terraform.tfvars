# Default configuration — uses starter tier for cost-conscious deployment.
# For other tiers, use: terraform apply -var-file=environments/<tier>.tfvars
#
# Available tiers:
#   starter.tfvars     — ~$30-50/mo   (EC2 only, Docker Compose for DB/Redis)
#   optimized.tfvars   — ~$80-120/mo  (managed RDS + ElastiCache, no NAT)
#   production.tfvars  — ~$300-450/mo (full HA: Multi-AZ, NAT, private subnet)

aws_region   = "us-east-1"
environment  = "starter"
project_name = "algo-trading"

# --- Starter tier defaults ---
ec2_instance_type       = "t3.micro"
ec2_volume_size         = 20
ec2_in_public_subnet    = true
ec2_detailed_monitoring = false

enable_nat_gateway = false
enable_managed_db  = false
enable_elasticache = false
enable_alb         = false

db_instance_class = "db.t3.micro"
cache_node_type   = "cache.t3.micro"
db_name           = "algo_trading"
db_username       = "algo_trading"

watchdog_schedule = "rate(5 minutes)"
