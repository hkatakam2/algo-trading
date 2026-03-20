#!/usr/bin/env bash
# bootstrap-backend.sh — Create the S3 bucket and DynamoDB table for Terraform remote state.
#
# Run this ONCE before the first `terraform init`.
# Requires AWS CLI configured with appropriate permissions.

set -euo pipefail

REGION="us-east-1"
STATE_BUCKET="algo-trading-terraform-state"
LOCK_TABLE="algo-trading-terraform-lock"

RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m'

log_info()  { echo -e "${GREEN}[INFO]${NC}  $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $*"; }

# Verify AWS credentials
if ! aws sts get-caller-identity &>/dev/null; then
    log_error "AWS credentials not configured. Run 'aws configure' first."
    exit 1
fi

ACCOUNT_ID=$(aws sts get-caller-identity --query 'Account' --output text)
log_info "AWS Account: $ACCOUNT_ID"

# 1. Create S3 bucket for Terraform state
if aws s3api head-bucket --bucket "$STATE_BUCKET" 2>/dev/null; then
    log_info "S3 bucket already exists: $STATE_BUCKET"
else
    log_info "Creating S3 bucket: $STATE_BUCKET"
    aws s3api create-bucket \
        --bucket "$STATE_BUCKET" \
        --region "$REGION"

    # Enable versioning
    aws s3api put-bucket-versioning \
        --bucket "$STATE_BUCKET" \
        --versioning-configuration Status=Enabled

    # Enable encryption
    aws s3api put-bucket-encryption \
        --bucket "$STATE_BUCKET" \
        --server-side-encryption-configuration '{
            "Rules": [{
                "ApplyServerSideEncryptionByDefault": {
                    "SSEAlgorithm": "aws:kms"
                },
                "BucketKeyEnabled": true
            }]
        }'

    # Block all public access
    aws s3api put-public-access-block \
        --bucket "$STATE_BUCKET" \
        --public-access-block-configuration \
            BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

    log_info "S3 bucket created and configured: $STATE_BUCKET"
fi

# 2. Create DynamoDB table for state locking
if aws dynamodb describe-table --table-name "$LOCK_TABLE" --region "$REGION" &>/dev/null; then
    log_info "DynamoDB table already exists: $LOCK_TABLE"
else
    log_info "Creating DynamoDB table: $LOCK_TABLE"
    aws dynamodb create-table \
        --table-name "$LOCK_TABLE" \
        --attribute-definitions AttributeName=LockID,AttributeType=S \
        --key-schema AttributeName=LockID,KeyType=HASH \
        --billing-mode PAY_PER_REQUEST \
        --region "$REGION"

    aws dynamodb wait table-exists --table-name "$LOCK_TABLE" --region "$REGION"
    log_info "DynamoDB table created: $LOCK_TABLE"
fi

echo ""
log_info "Backend bootstrap complete. You can now run:"
log_info "  cd infra && terraform init"
