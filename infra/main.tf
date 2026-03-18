locals {
  name_prefix = "${var.project_name}-${var.environment}"
}

# --- Networking ---

module "vpc" {
  source = "./modules/vpc"

  name_prefix        = local.name_prefix
  vpc_cidr           = var.vpc_cidr
  enable_nat_gateway = var.enable_nat_gateway
}

# --- Security ---

module "security" {
  source = "./modules/security"

  name_prefix       = local.name_prefix
  vpc_id            = module.vpc.vpc_id
  allowed_ssh_cidrs = var.allowed_ssh_cidrs
}

module "iam" {
  source = "./modules/iam"

  name_prefix   = local.name_prefix
  aws_region    = var.aws_region
  s3_bucket_arn = module.s3.bucket_arn
}

# --- Data Stores ---

module "database" {
  source = "./modules/database"
  count  = var.enable_managed_db ? 1 : 0

  name_prefix                  = local.name_prefix
  subnet_ids                   = module.vpc.private_subnet_ids
  security_group_id            = module.security.rds_security_group_id
  instance_class               = var.db_instance_class
  db_name                      = var.db_name
  db_username                  = var.db_username
  multi_az                     = var.db_multi_az
  performance_insights_enabled = var.db_performance_insights
  allocated_storage            = var.db_allocated_storage
  max_allocated_storage        = var.db_max_allocated_storage
  backup_retention_period      = var.db_backup_retention_period
}

module "cache" {
  source = "./modules/cache"
  count  = var.enable_elasticache ? 1 : 0

  name_prefix       = local.name_prefix
  subnet_ids        = module.vpc.private_subnet_ids
  security_group_id = module.security.redis_security_group_id
  node_type         = var.cache_node_type
}

module "s3" {
  source = "./modules/s3"

  name_prefix = local.name_prefix
}

# --- Compute ---

module "compute" {
  source = "./modules/compute"

  name_prefix           = local.name_prefix
  subnet_id             = var.ec2_in_public_subnet ? module.vpc.public_subnet_ids[0] : module.vpc.private_subnet_ids[0]
  security_group_id     = module.security.ec2_security_group_id
  instance_type         = var.ec2_instance_type
  instance_profile_name = module.iam.instance_profile_name
  key_pair_name         = var.ec2_key_pair_name
  volume_size           = var.ec2_volume_size
  detailed_monitoring   = var.ec2_detailed_monitoring
}

# --- Load Balancer ---

module "load_balancer" {
  source = "./modules/load_balancer"
  count  = var.enable_alb ? 1 : 0

  name_prefix       = local.name_prefix
  vpc_id            = module.vpc.vpc_id
  public_subnet_ids = module.vpc.public_subnet_ids
  security_group_id = module.security.alb_security_group_id
  ec2_instance_id   = module.compute.instance_id
}

# --- Watchdog Lambda ---

module "lambda" {
  source = "./modules/lambda"

  name_prefix       = local.name_prefix
  subnet_ids        = module.vpc.private_subnet_ids
  security_group_id = module.security.lambda_security_group_id
  schedule          = var.watchdog_schedule
  iam_role_arn      = module.iam.lambda_role_arn
}
