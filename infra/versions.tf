terraform {
  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "algo-trading"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}

# Cross-region provider for watchdog Lambda (independent failure domain)
provider "aws" {
  alias  = "watchdog"
  region = var.watchdog_region

  default_tags {
    tags = {
      Project     = "algo-trading"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}
