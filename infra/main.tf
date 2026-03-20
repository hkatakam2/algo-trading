locals {
  name_prefix                       = "${var.project_name}-${var.environment}"
  cloudwatch_agent_config_parameter = "/${var.project_name}-${var.environment}/cloudwatch-agent/config"
}

# --- Networking ---

module "vpc" {
  source = "./modules/vpc"

  name_prefix = local.name_prefix
  vpc_cidr    = var.vpc_cidr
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

# --- Secrets ---

module "secrets" {
  source = "./modules/secrets"

  name_prefix   = local.name_prefix
  secret_prefix = "algo-trading"
}

# --- Data Stores ---

module "database" {
  source = "./modules/database"

  name_prefix       = local.name_prefix
  subnet_ids        = module.vpc.private_subnet_ids
  security_group_id = module.security.rds_security_group_id
  instance_class    = var.db_instance_class
  db_name           = var.db_name
  db_username       = var.db_username
}

module "cache" {
  source = "./modules/cache"

  name_prefix       = local.name_prefix
  subnet_ids        = module.vpc.private_subnet_ids
  security_group_id = module.security.redis_security_group_id
  node_type         = var.cache_node_type
  auth_token        = var.redis_auth_token
}

module "s3" {
  source = "./modules/s3"

  name_prefix = local.name_prefix
}

# --- Container Registry ---

module "ecr" {
  source = "./modules/ecr"

  name_prefix = local.name_prefix
}

# --- Compute ---

module "compute" {
  source = "./modules/compute"

  name_prefix                       = local.name_prefix
  subnet_id                         = module.vpc.private_subnet_ids[0]
  security_group_id                 = module.security.ec2_security_group_id
  instance_type                     = var.ec2_instance_type
  instance_profile_name             = module.iam.instance_profile_name
  key_pair_name                     = var.ec2_key_pair_name
  cloudwatch_agent_config_parameter = local.cloudwatch_agent_config_parameter
}

# --- Load Balancer ---

module "load_balancer" {
  source = "./modules/load_balancer"

  name_prefix       = local.name_prefix
  vpc_id            = module.vpc.vpc_id
  public_subnet_ids = module.vpc.public_subnet_ids
  security_group_id = module.security.alb_security_group_id
  ec2_instance_id   = module.compute.instance_id
  certificate_arn   = var.acm_certificate_arn
}

# --- Watchdog Lambda ---

module "lambda" {
  source = "./modules/lambda"

  name_prefix       = local.name_prefix
  subnet_ids        = module.vpc.private_subnet_ids
  security_group_id = module.security.lambda_security_group_id
  schedule          = var.watchdog_schedule
  iam_role_arn      = module.iam.lambda_role_arn
  aws_secret_name   = module.secrets.watchdog_secret_name
}

# --- Cross-Region Watchdog (us-west-2) ---

module "watchdog_cross_region" {
  source = "./modules/watchdog_cross_region"

  providers = {
    aws = aws.watchdog
  }

  name_prefix             = local.name_prefix
  health_check_url        = var.watchdog_health_check_url
  schedule                = var.watchdog_schedule
  failure_threshold       = 3
  emergency_close_enabled = var.watchdog_emergency_close_enabled
  alarm_email             = var.alarm_email
}

# --- Monitoring & Alerting ---

module "monitoring" {
  source = "./modules/monitoring"

  name_prefix             = local.name_prefix
  ec2_instance_id         = module.compute.instance_id
  alb_arn_suffix          = module.load_balancer.alb_arn_suffix
  target_group_arn_suffix = module.load_balancer.target_group_arn_suffix
  rds_instance_identifier = module.database.identifier
  alarm_email             = var.alarm_email
}

# --- CI/CD ---

module "cicd" {
  source = "./modules/cicd"

  name_prefix        = local.name_prefix
  aws_region         = var.aws_region
  github_repository  = var.github_repository
  ecr_repository_arn = module.ecr.repository_arn
  ec2_instance_id    = module.compute.instance_id
}
