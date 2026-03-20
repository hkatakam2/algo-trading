#!/usr/bin/env bash
# deploy.sh — Pre-flight checks and guided terraform apply for algo-trading infrastructure.
#
# Usage: ./scripts/deploy.sh [plan|apply|destroy]
#   plan    — Run terraform plan only (default)
#   apply   — Run terraform plan then apply
#   destroy — Run terraform destroy (requires confirmation)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INFRA_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ACTION="${1:-plan}"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_info()  { echo -e "${GREEN}[INFO]${NC}  $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $*"; }

# ---- Pre-flight checks ----

preflight_pass=true

# 1. Check terraform is installed
if ! command -v terraform &>/dev/null; then
    log_error "Terraform not found. Install from https://developer.hashicorp.com/terraform/install"
    exit 1
fi
log_info "Terraform version: $(terraform version -json | python3 -c 'import sys,json; print(json.load(sys.stdin)["terraform_version"])')"

# 2. Check AWS CLI is installed and configured
if ! command -v aws &>/dev/null; then
    log_error "AWS CLI not found. Install from https://docs.aws.amazon.com/cli/latest/userguide/install-cliv2.html"
    exit 1
fi

# 3. Verify AWS credentials are valid
if ! aws sts get-caller-identity &>/dev/null; then
    log_error "AWS credentials not configured or expired. Run 'aws configure' or set AWS_PROFILE."
    exit 1
fi

ACCOUNT_ID=$(aws sts get-caller-identity --query 'Account' --output text)
IDENTITY_ARN=$(aws sts get-caller-identity --query 'Arn' --output text)
log_info "AWS Account: $ACCOUNT_ID"
log_info "AWS Identity: $IDENTITY_ARN"

# 4. Verify MFA/2FA is enabled on the root account (checks for virtual MFA devices)
MFA_DEVICES=$(aws iam list-mfa-devices --query 'MFADevices' --output text 2>/dev/null || echo "SKIP")
if [ "$MFA_DEVICES" = "SKIP" ]; then
    log_warn "Could not check MFA status (may lack IAM permissions). Verify 2FA is enabled manually."
elif [ -z "$MFA_DEVICES" ]; then
    log_warn "No MFA devices found for current IAM user. Ensure 2FA is enabled on the AWS account."
    preflight_pass=false
else
    log_info "MFA device detected for current user."
fi

# 5. Check that backend resources exist (S3 bucket + DynamoDB table)
STATE_BUCKET="algo-trading-terraform-state"
LOCK_TABLE="algo-trading-terraform-lock"

if aws s3api head-bucket --bucket "$STATE_BUCKET" 2>/dev/null; then
    log_info "Terraform state bucket exists: $STATE_BUCKET"
else
    log_warn "Terraform state bucket '$STATE_BUCKET' not found. Create it first (see backend.tf comments)."
    preflight_pass=false
fi

if aws dynamodb describe-table --table-name "$LOCK_TABLE" &>/dev/null; then
    log_info "Terraform lock table exists: $LOCK_TABLE"
else
    log_warn "Terraform lock table '$LOCK_TABLE' not found. Create it first (see backend.tf comments)."
    preflight_pass=false
fi

# 6. Market hours check — warn if deploying during US market hours
CURRENT_HOUR_ET=$(TZ="America/New_York" date +%H)
CURRENT_DOW=$(TZ="America/New_York" date +%u)  # 1=Monday, 7=Sunday
if [ "$CURRENT_DOW" -le 5 ] && [ "$CURRENT_HOUR_ET" -ge 9 ] && [ "$CURRENT_HOUR_ET" -lt 16 ]; then
    log_warn "US equity markets are currently OPEN. Deploying during market hours is discouraged."
    if [ "$ACTION" = "apply" ]; then
        read -rp "Continue anyway? (y/N): " confirm
        [ "$confirm" = "y" ] || exit 1
    fi
fi

if [ "$preflight_pass" = false ]; then
    log_warn "Some pre-flight checks did not pass. Review warnings above."
    if [ "$ACTION" = "apply" ]; then
        read -rp "Continue with apply despite warnings? (y/N): " confirm
        [ "$confirm" = "y" ] || exit 1
    fi
fi

# ---- Terraform operations ----

cd "$INFRA_DIR"

log_info "Running terraform init..."
terraform init -upgrade

log_info "Running terraform validate..."
terraform validate

log_info "Running terraform plan..."
terraform plan -out=tfplan

if [ "$ACTION" = "apply" ]; then
    echo ""
    log_warn "About to apply the above plan to AWS account $ACCOUNT_ID."
    read -rp "Type 'yes' to confirm: " confirm
    if [ "$confirm" = "yes" ]; then
        terraform apply tfplan
        log_info "Apply complete. Run ./scripts/verify.sh to validate resources."
    else
        log_info "Apply cancelled."
    fi
    rm -f tfplan
elif [ "$ACTION" = "destroy" ]; then
    echo ""
    log_error "DANGER: This will destroy all algo-trading infrastructure in account $ACCOUNT_ID."
    log_error "RDS has deletion_protection=true — you must disable it first in the console."
    read -rp "Type 'destroy' to confirm: " confirm
    if [ "$confirm" = "destroy" ]; then
        terraform destroy
    else
        log_info "Destroy cancelled."
    fi
    rm -f tfplan
else
    log_info "Plan complete. Run './scripts/deploy.sh apply' to provision resources."
    rm -f tfplan
fi
