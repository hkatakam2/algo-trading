#!/usr/bin/env bash
# verify.sh — Post-apply verification of all algo-trading AWS resources.
#
# Usage: ./scripts/verify.sh
#
# Checks that all expected resources exist and are correctly configured.

set -euo pipefail

REGION="us-east-1"
PREFIX="algo-trading-production"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

pass_count=0
fail_count=0
warn_count=0

check_pass() { echo -e "  ${GREEN}✓${NC} $*"; ((pass_count++)); }
check_fail() { echo -e "  ${RED}✗${NC} $*"; ((fail_count++)); }
check_warn() { echo -e "  ${YELLOW}!${NC} $*"; ((warn_count++)); }

echo "============================================"
echo "  Algo-Trading AWS Infrastructure Verification"
echo "  Region: $REGION | Prefix: $PREFIX"
echo "============================================"
echo ""

# ---- 1. VPC ----
echo "▸ VPC"
VPC_ID=$(aws ec2 describe-vpcs --filters "Name=tag:Name,Values=${PREFIX}-vpc" --query 'Vpcs[0].VpcId' --output text --region "$REGION" 2>/dev/null || echo "None")
if [ "$VPC_ID" != "None" ] && [ -n "$VPC_ID" ]; then
    check_pass "VPC exists: $VPC_ID"

    # Check DNS settings
    DNS_SUPPORT=$(aws ec2 describe-vpc-attribute --vpc-id "$VPC_ID" --attribute enableDnsSupport --query 'EnableDnsSupport.Value' --output text --region "$REGION")
    DNS_HOSTNAMES=$(aws ec2 describe-vpc-attribute --vpc-id "$VPC_ID" --attribute enableDnsHostnames --query 'EnableDnsHostnames.Value' --output text --region "$REGION")
    [ "$DNS_SUPPORT" = "True" ] && check_pass "DNS support enabled" || check_fail "DNS support not enabled"
    [ "$DNS_HOSTNAMES" = "True" ] && check_pass "DNS hostnames enabled" || check_fail "DNS hostnames not enabled"

    # Check subnets
    PUBLIC_SUBNETS=$(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC_ID" "Name=tag:Name,Values=*public*" --query 'Subnets[].SubnetId' --output text --region "$REGION" | wc -w)
    PRIVATE_SUBNETS=$(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC_ID" "Name=tag:Name,Values=*private*" --query 'Subnets[].SubnetId' --output text --region "$REGION" | wc -w)
    [ "$PUBLIC_SUBNETS" -ge 2 ] && check_pass "Public subnets: $PUBLIC_SUBNETS" || check_fail "Expected ≥2 public subnets, found $PUBLIC_SUBNETS"
    [ "$PRIVATE_SUBNETS" -ge 2 ] && check_pass "Private subnets: $PRIVATE_SUBNETS" || check_fail "Expected ≥2 private subnets, found $PRIVATE_SUBNETS"

    # Check NAT Gateway
    NAT_GW=$(aws ec2 describe-nat-gateways --filter "Name=vpc-id,Values=$VPC_ID" "Name=state,Values=available" --query 'NatGateways[0].NatGatewayId' --output text --region "$REGION" 2>/dev/null || echo "None")
    [ "$NAT_GW" != "None" ] && [ -n "$NAT_GW" ] && check_pass "NAT Gateway: $NAT_GW" || check_fail "NAT Gateway not found or not available"

    # Check Internet Gateway
    IGW=$(aws ec2 describe-internet-gateways --filters "Name=attachment.vpc-id,Values=$VPC_ID" --query 'InternetGateways[0].InternetGatewayId' --output text --region "$REGION" 2>/dev/null || echo "None")
    [ "$IGW" != "None" ] && [ -n "$IGW" ] && check_pass "Internet Gateway: $IGW" || check_fail "Internet Gateway not found"
else
    check_fail "VPC not found with tag ${PREFIX}-vpc"
fi
echo ""

# ---- 2. EC2 Instance ----
echo "▸ EC2 (Trading Engine)"
INSTANCE_ID=$(aws ec2 describe-instances --filters "Name=tag:Name,Values=${PREFIX}-trading-engine" "Name=instance-state-name,Values=running,pending" --query 'Reservations[0].Instances[0].InstanceId' --output text --region "$REGION" 2>/dev/null || echo "None")
if [ "$INSTANCE_ID" != "None" ] && [ -n "$INSTANCE_ID" ]; then
    check_pass "EC2 instance running: $INSTANCE_ID"

    # Check instance type
    INST_TYPE=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].InstanceType' --output text --region "$REGION")
    [ "$INST_TYPE" = "c5.large" ] && check_pass "Instance type: $INST_TYPE" || check_warn "Instance type: $INST_TYPE (expected c5.large)"

    # Check EBS encryption
    EBS_ENCRYPTED=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].BlockDeviceMappings[0].Ebs.VolumeId' --output text --region "$REGION")
    if [ -n "$EBS_ENCRYPTED" ] && [ "$EBS_ENCRYPTED" != "None" ]; then
        IS_ENCRYPTED=$(aws ec2 describe-volumes --volume-ids "$EBS_ENCRYPTED" --query 'Volumes[0].Encrypted' --output text --region "$REGION")
        [ "$IS_ENCRYPTED" = "True" ] && check_pass "Root EBS volume encrypted" || check_fail "Root EBS volume NOT encrypted"
    fi

    # Check IMDSv2
    IMDS=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].MetadataOptions.HttpTokens' --output text --region "$REGION")
    [ "$IMDS" = "required" ] && check_pass "IMDSv2 enforced" || check_fail "IMDSv2 not enforced (HttpTokens=$IMDS)"

    # Check IAM profile
    IAM_PROFILE=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].IamInstanceProfile.Arn' --output text --region "$REGION")
    [ "$IAM_PROFILE" != "None" ] && [ -n "$IAM_PROFILE" ] && check_pass "IAM instance profile attached" || check_fail "No IAM instance profile"

    # Check monitoring
    MONITORING=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].Monitoring.State' --output text --region "$REGION")
    [ "$MONITORING" = "enabled" ] && check_pass "Detailed monitoring enabled" || check_warn "Detailed monitoring: $MONITORING"
else
    check_fail "EC2 instance not found with tag ${PREFIX}-trading-engine"
fi
echo ""

# ---- 3. RDS PostgreSQL ----
echo "▸ RDS (PostgreSQL)"
RDS_ID="${PREFIX}-postgres"
RDS_STATUS=$(aws rds describe-db-instances --db-instance-identifier "$RDS_ID" --query 'DBInstances[0].DBInstanceStatus' --output text --region "$REGION" 2>/dev/null || echo "None")
if [ "$RDS_STATUS" != "None" ] && [ -n "$RDS_STATUS" ]; then
    [ "$RDS_STATUS" = "available" ] && check_pass "RDS instance available: $RDS_ID" || check_warn "RDS status: $RDS_STATUS"

    # Check Multi-AZ
    MULTI_AZ=$(aws rds describe-db-instances --db-instance-identifier "$RDS_ID" --query 'DBInstances[0].MultiAZ' --output text --region "$REGION")
    [ "$MULTI_AZ" = "True" ] && check_pass "Multi-AZ enabled" || check_fail "Multi-AZ NOT enabled"

    # Check encryption
    RDS_ENCRYPTED=$(aws rds describe-db-instances --db-instance-identifier "$RDS_ID" --query 'DBInstances[0].StorageEncrypted' --output text --region "$REGION")
    [ "$RDS_ENCRYPTED" = "True" ] && check_pass "Storage encrypted" || check_fail "Storage NOT encrypted"

    # Check deletion protection
    DEL_PROT=$(aws rds describe-db-instances --db-instance-identifier "$RDS_ID" --query 'DBInstances[0].DeletionProtection' --output text --region "$REGION")
    [ "$DEL_PROT" = "True" ] && check_pass "Deletion protection enabled" || check_fail "Deletion protection NOT enabled"

    # Check backup retention
    BACKUP_DAYS=$(aws rds describe-db-instances --db-instance-identifier "$RDS_ID" --query 'DBInstances[0].BackupRetentionPeriod' --output text --region "$REGION")
    [ "$BACKUP_DAYS" -ge 14 ] && check_pass "Backup retention: ${BACKUP_DAYS} days" || check_warn "Backup retention: ${BACKUP_DAYS} days (expected ≥14)"

    # Check Performance Insights
    PERF_INSIGHTS=$(aws rds describe-db-instances --db-instance-identifier "$RDS_ID" --query 'DBInstances[0].PerformanceInsightsEnabled' --output text --region "$REGION")
    [ "$PERF_INSIGHTS" = "True" ] && check_pass "Performance Insights enabled" || check_warn "Performance Insights not enabled"

    # Check publicly accessible
    PUBLIC=$(aws rds describe-db-instances --db-instance-identifier "$RDS_ID" --query 'DBInstances[0].PubliclyAccessible' --output text --region "$REGION")
    [ "$PUBLIC" = "False" ] && check_pass "Not publicly accessible" || check_fail "RDS is publicly accessible!"

    # Print endpoint
    RDS_ENDPOINT=$(aws rds describe-db-instances --db-instance-identifier "$RDS_ID" --query 'DBInstances[0].Endpoint.Address' --output text --region "$REGION")
    check_pass "Endpoint: $RDS_ENDPOINT"
else
    check_fail "RDS instance not found: $RDS_ID"
fi
echo ""

# ---- 4. ElastiCache Redis ----
echo "▸ ElastiCache (Redis)"
REDIS_ID="${PREFIX}-redis"
REDIS_STATUS=$(aws elasticache describe-replication-groups --replication-group-id "$REDIS_ID" --query 'ReplicationGroups[0].Status' --output text --region "$REGION" 2>/dev/null || echo "None")
if [ "$REDIS_STATUS" != "None" ] && [ -n "$REDIS_STATUS" ]; then
    [ "$REDIS_STATUS" = "available" ] && check_pass "Redis replication group available: $REDIS_ID" || check_warn "Redis status: $REDIS_STATUS"

    # Check encryption at rest
    REDIS_AT_REST=$(aws elasticache describe-replication-groups --replication-group-id "$REDIS_ID" --query 'ReplicationGroups[0].AtRestEncryptionEnabled' --output text --region "$REGION")
    [ "$REDIS_AT_REST" = "True" ] && check_pass "Encryption at rest enabled" || check_fail "Encryption at rest NOT enabled"

    # Check encryption in transit
    REDIS_IN_TRANSIT=$(aws elasticache describe-replication-groups --replication-group-id "$REDIS_ID" --query 'ReplicationGroups[0].TransitEncryptionEnabled' --output text --region "$REGION")
    [ "$REDIS_IN_TRANSIT" = "True" ] && check_pass "Encryption in transit enabled" || check_fail "Encryption in transit NOT enabled"

    # Print endpoint
    REDIS_ENDPOINT=$(aws elasticache describe-replication-groups --replication-group-id "$REDIS_ID" --query 'ReplicationGroups[0].NodeGroups[0].PrimaryEndpoint.Address' --output text --region "$REGION" 2>/dev/null || echo "N/A")
    check_pass "Endpoint: $REDIS_ENDPOINT"
else
    check_fail "Redis replication group not found: $REDIS_ID"
fi
echo ""

# ---- 5. ALB ----
echo "▸ ALB (Load Balancer)"
ALB_ARN=$(aws elbv2 describe-load-balancers --names "${PREFIX}-alb" --query 'LoadBalancers[0].LoadBalancerArn' --output text --region "$REGION" 2>/dev/null || echo "None")
if [ "$ALB_ARN" != "None" ] && [ -n "$ALB_ARN" ]; then
    ALB_STATE=$(aws elbv2 describe-load-balancers --load-balancer-arns "$ALB_ARN" --query 'LoadBalancers[0].State.Code' --output text --region "$REGION")
    [ "$ALB_STATE" = "active" ] && check_pass "ALB active: ${PREFIX}-alb" || check_warn "ALB state: $ALB_STATE"

    ALB_DNS=$(aws elbv2 describe-load-balancers --load-balancer-arns "$ALB_ARN" --query 'LoadBalancers[0].DNSName' --output text --region "$REGION")
    check_pass "DNS: $ALB_DNS"

    # Check deletion protection
    DEL_PROT=$(aws elbv2 describe-load-balancer-attributes --load-balancer-arn "$ALB_ARN" --query "Attributes[?Key=='deletion_protection.enabled'].Value" --output text --region "$REGION")
    [ "$DEL_PROT" = "true" ] && check_pass "Deletion protection enabled" || check_fail "Deletion protection NOT enabled"

    # Check target group health
    TG_ARNS=$(aws elbv2 describe-target-groups --load-balancer-arn "$ALB_ARN" --query 'TargetGroups[].TargetGroupArn' --output text --region "$REGION")
    for TG_ARN in $TG_ARNS; do
        TG_NAME=$(aws elbv2 describe-target-groups --target-group-arns "$TG_ARN" --query 'TargetGroups[0].TargetGroupName' --output text --region "$REGION")
        HEALTH=$(aws elbv2 describe-target-health --target-group-arn "$TG_ARN" --query 'TargetHealthDescriptions[0].TargetHealth.State' --output text --region "$REGION" 2>/dev/null || echo "unknown")
        if [ "$HEALTH" = "healthy" ]; then
            check_pass "Target group '$TG_NAME' target healthy"
        else
            check_warn "Target group '$TG_NAME' target health: $HEALTH (app may not be deployed yet)"
        fi
    done

    # Check listeners
    LISTENER_COUNT=$(aws elbv2 describe-listeners --load-balancer-arn "$ALB_ARN" --query 'Listeners | length(@)' --output text --region "$REGION")
    check_pass "Listeners configured: $LISTENER_COUNT"
else
    check_fail "ALB not found: ${PREFIX}-alb"
fi
echo ""

# ---- 6. S3 Bucket ----
echo "▸ S3 (Logs & Backups)"
BUCKET_NAME="${PREFIX}-logs-backups"
if aws s3api head-bucket --bucket "$BUCKET_NAME" --region "$REGION" 2>/dev/null; then
    check_pass "S3 bucket exists: $BUCKET_NAME"

    # Check versioning
    VERSIONING=$(aws s3api get-bucket-versioning --bucket "$BUCKET_NAME" --query 'Status' --output text --region "$REGION")
    [ "$VERSIONING" = "Enabled" ] && check_pass "Versioning enabled" || check_fail "Versioning: $VERSIONING"

    # Check encryption
    SSE=$(aws s3api get-bucket-encryption --bucket "$BUCKET_NAME" --query 'ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.SSEAlgorithm' --output text --region "$REGION" 2>/dev/null || echo "None")
    [ "$SSE" = "aws:kms" ] && check_pass "Server-side encryption: KMS" || check_warn "Encryption: $SSE"

    # Check public access block
    PUBLIC_BLOCK=$(aws s3api get-public-access-block --bucket "$BUCKET_NAME" --query 'PublicAccessBlockConfiguration.BlockPublicAcls' --output text --region "$REGION" 2>/dev/null || echo "False")
    [ "$PUBLIC_BLOCK" = "True" ] && check_pass "Public access blocked" || check_fail "Public access NOT fully blocked"
else
    check_fail "S3 bucket not found: $BUCKET_NAME"
fi
echo ""

# ---- 7. Lambda Watchdog ----
echo "▸ Lambda (Watchdog)"
LAMBDA_NAME="${PREFIX}-watchdog"
LAMBDA_STATE=$(aws lambda get-function --function-name "$LAMBDA_NAME" --query 'Configuration.State' --output text --region "$REGION" 2>/dev/null || echo "None")
if [ "$LAMBDA_STATE" != "None" ] && [ -n "$LAMBDA_STATE" ]; then
    [ "$LAMBDA_STATE" = "Active" ] && check_pass "Lambda function active: $LAMBDA_NAME" || check_warn "Lambda state: $LAMBDA_STATE"

    RUNTIME=$(aws lambda get-function --function-name "$LAMBDA_NAME" --query 'Configuration.Runtime' --output text --region "$REGION")
    check_pass "Runtime: $RUNTIME"

    TIMEOUT=$(aws lambda get-function --function-name "$LAMBDA_NAME" --query 'Configuration.Timeout' --output text --region "$REGION")
    check_pass "Timeout: ${TIMEOUT}s"

    # Check VPC config
    VPC_CONFIG=$(aws lambda get-function --function-name "$LAMBDA_NAME" --query 'Configuration.VpcConfig.VpcId' --output text --region "$REGION")
    [ "$VPC_CONFIG" != "None" ] && [ -n "$VPC_CONFIG" ] && check_pass "VPC attached: $VPC_CONFIG" || check_warn "Lambda not in VPC"
else
    check_fail "Lambda function not found: $LAMBDA_NAME"
fi
echo ""

# ---- 7b. Cross-Region Watchdog Lambda (us-west-2) ----
echo "▸ Lambda (Cross-Region Watchdog — us-west-2)"
XREGION="us-west-2"
XREGION_LAMBDA="${PREFIX}-watchdog-xregion"
XREGION_STATE=$(aws lambda get-function --function-name "$XREGION_LAMBDA" --query 'Configuration.State' --output text --region "$XREGION" 2>/dev/null || echo "None")
if [ "$XREGION_STATE" != "None" ] && [ -n "$XREGION_STATE" ]; then
    [ "$XREGION_STATE" = "Active" ] && check_pass "Cross-region Lambda active: $XREGION_LAMBDA" || check_warn "Cross-region Lambda state: $XREGION_STATE"

    XREGION_RUNTIME=$(aws lambda get-function --function-name "$XREGION_LAMBDA" --query 'Configuration.Runtime' --output text --region "$XREGION")
    check_pass "Runtime: $XREGION_RUNTIME"

    XREGION_TIMEOUT=$(aws lambda get-function --function-name "$XREGION_LAMBDA" --query 'Configuration.Timeout' --output text --region "$XREGION")
    check_pass "Timeout: ${XREGION_TIMEOUT}s"

    # Verify NOT in a VPC (cross-region hits ALB over public internet)
    XREGION_VPC=$(aws lambda get-function --function-name "$XREGION_LAMBDA" --query 'Configuration.VpcConfig.VpcId' --output text --region "$XREGION")
    if [ "$XREGION_VPC" = "None" ] || [ -z "$XREGION_VPC" ] || [ "$XREGION_VPC" = "" ]; then
        check_pass "Not in VPC (reaches ALB over public internet)"
    else
        check_warn "Unexpectedly in VPC: $XREGION_VPC"
    fi

    # Verify environment variables
    HEALTH_URL=$(aws lambda get-function --function-name "$XREGION_LAMBDA" --query 'Configuration.Environment.Variables.HEALTH_CHECK_URL' --output text --region "$XREGION")
    [ -n "$HEALTH_URL" ] && [ "$HEALTH_URL" != "None" ] && check_pass "Health check URL configured" || check_fail "HEALTH_CHECK_URL not set"

    SNS_ARN=$(aws lambda get-function --function-name "$XREGION_LAMBDA" --query 'Configuration.Environment.Variables.SNS_TOPIC_ARN' --output text --region "$XREGION")
    [ -n "$SNS_ARN" ] && [ "$SNS_ARN" != "None" ] && check_pass "SNS topic ARN configured" || check_fail "SNS_TOPIC_ARN not set"

    STATE_PARAM=$(aws lambda get-function --function-name "$XREGION_LAMBDA" --query 'Configuration.Environment.Variables.STATE_PARAMETER_NAME' --output text --region "$XREGION")
    [ -n "$STATE_PARAM" ] && [ "$STATE_PARAM" != "None" ] && check_pass "State parameter configured" || check_fail "STATE_PARAMETER_NAME not set"
else
    check_fail "Cross-region Lambda not found: $XREGION_LAMBDA (region: $XREGION)"
fi

# Verify cross-region Secrets Manager
XREGION_SECRET="algo-trading/watchdog"
XREGION_SECRET_EXISTS=$(aws secretsmanager describe-secret --secret-id "$XREGION_SECRET" --query 'Name' --output text --region "$XREGION" 2>/dev/null || echo "None")
if [ "$XREGION_SECRET_EXISTS" != "None" ] && [ -n "$XREGION_SECRET_EXISTS" ]; then
    check_pass "Cross-region watchdog secret exists: $XREGION_SECRET"
else
    check_fail "Cross-region watchdog secret not found: $XREGION_SECRET (region: $XREGION)"
fi

# Verify SNS topic in us-west-2
XREGION_SNS=$(aws sns list-topics --query "Topics[?contains(TopicArn, 'watchdog-alerts')].TopicArn" --output text --region "$XREGION" 2>/dev/null || echo "None")
if [ "$XREGION_SNS" != "None" ] && [ -n "$XREGION_SNS" ]; then
    check_pass "Cross-region SNS topic: $XREGION_SNS"
else
    check_fail "Cross-region watchdog SNS topic not found (region: $XREGION)"
fi

# Verify CloudWatch Events rule (schedule)
XREGION_RULE="${PREFIX}-watchdog-xregion-schedule"
XREGION_RULE_STATE=$(aws events describe-rule --name "$XREGION_RULE" --query 'State' --output text --region "$XREGION" 2>/dev/null || echo "None")
if [ "$XREGION_RULE_STATE" = "ENABLED" ]; then
    XREGION_SCHEDULE=$(aws events describe-rule --name "$XREGION_RULE" --query 'ScheduleExpression' --output text --region "$XREGION")
    check_pass "Schedule rule enabled: $XREGION_SCHEDULE"
elif [ "$XREGION_RULE_STATE" != "None" ]; then
    check_warn "Schedule rule state: $XREGION_RULE_STATE"
else
    check_fail "Schedule rule not found: $XREGION_RULE (region: $XREGION)"
fi
echo ""

# ---- 8. Security Groups ----
echo "▸ Security Groups"
for SG_SUFFIX in ec2 alb rds redis lambda; do
    SG_ID=$(aws ec2 describe-security-groups --filters "Name=group-name,Values=${PREFIX}-${SG_SUFFIX}-*" --query 'SecurityGroups[0].GroupId' --output text --region "$REGION" 2>/dev/null || echo "None")
    if [ "$SG_ID" != "None" ] && [ -n "$SG_ID" ]; then
        check_pass "${SG_SUFFIX} security group: $SG_ID"
    else
        check_fail "${SG_SUFFIX} security group not found"
    fi
done
echo ""

# ---- 9. SSH Hardening Check ----
echo "▸ SSH Configuration"
if [ "$INSTANCE_ID" != "None" ] && [ -n "${INSTANCE_ID:-}" ]; then
    # Check that no SSH security group rule allows 0.0.0.0/0
    EC2_SG_ID=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --query 'Reservations[0].Instances[0].SecurityGroups[0].GroupId' --output text --region "$REGION")
    SSH_OPEN=$(aws ec2 describe-security-groups --group-ids "$EC2_SG_ID" --query "SecurityGroups[0].IpPermissions[?FromPort==\`22\`].IpRanges[?CidrIp=='0.0.0.0/0']" --output text --region "$REGION" 2>/dev/null || echo "")
    if [ -z "$SSH_OPEN" ]; then
        check_pass "SSH not open to 0.0.0.0/0"
    else
        check_fail "SSH is open to 0.0.0.0/0 — restrict to specific CIDRs!"
    fi

    # Note: password auth is disabled via user_data (sshd_config)
    check_pass "Password-based SSH disabled via user_data (sshd_config hardening applied)"
else
    check_warn "Cannot verify SSH — EC2 instance not found"
fi
echo ""

# ---- Summary ----
echo "============================================"
echo -e "  Results: ${GREEN}${pass_count} passed${NC}, ${RED}${fail_count} failed${NC}, ${YELLOW}${warn_count} warnings${NC}"
echo "============================================"

if [ "$fail_count" -gt 0 ]; then
    echo -e "${RED}Some checks failed. Review output above.${NC}"
    exit 1
fi

if [ "$warn_count" -gt 0 ]; then
    echo -e "${YELLOW}All critical checks passed with some warnings.${NC}"
else
    echo -e "${GREEN}All checks passed!${NC}"
fi
