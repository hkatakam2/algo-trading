#!/usr/bin/env bash
# ec2-deploy.sh — Runs on the EC2 instance via SSM to deploy a new Docker image.
# Usage: ec2-deploy.sh <ecr_repository_url> <image_tag> <environment>
set -euo pipefail

ECR_REPO="$1"
IMAGE_TAG="$2"
ENVIRONMENT="${3:-paper}"
DEPLOY_DIR="/opt/algo-trading"
COMPOSE_FILE="${DEPLOY_DIR}/docker-compose.yml"
LOG_FILE="/var/log/algo-trading/deploy-$(date -u +%Y%m%d-%H%M%S).log"

mkdir -p /var/log/algo-trading

exec > >(tee -a "$LOG_FILE") 2>&1

echo "=== Deployment started ==="
echo "Image:       ${ECR_REPO}:${IMAGE_TAG}"
echo "Environment: ${ENVIRONMENT}"
echo "Timestamp:   $(date -u +%Y-%m-%dT%H:%M:%SZ)"

# Authenticate Docker to ECR
AWS_REGION=$(ec2-metadata --availability-zone | sed 's/placement: \(.*\).$/\1/')
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${ECR_REPO%%/*}"

# Pull the new image
echo "Pulling image..."
docker pull "${ECR_REPO}:${IMAGE_TAG}"

# Tag as latest for docker-compose
docker tag "${ECR_REPO}:${IMAGE_TAG}" "algo-trading:latest"
docker tag "${ECR_REPO}:${IMAGE_TAG}" "algo-trading:${IMAGE_TAG}"

# Update docker-compose to use the new image
cd "$DEPLOY_DIR"

# Stop trading engine (keep infrastructure services running)
echo "Stopping trading engine..."
docker-compose stop trading-engine || true

# Start with new image
echo "Starting trading engine with new image..."
docker-compose up -d trading-engine

# Wait for health check
echo "Waiting for health check..."
RETRIES=0
MAX_RETRIES=30
until curl -sf http://localhost:8000/health > /dev/null 2>&1; do
  RETRIES=$((RETRIES + 1))
  if [ "$RETRIES" -ge "$MAX_RETRIES" ]; then
    echo "ERROR: Health check failed after ${MAX_RETRIES} attempts"
    echo "Rolling back..."
    docker-compose stop trading-engine
    docker tag "algo-trading:previous" "algo-trading:latest" 2>/dev/null || true
    docker-compose up -d trading-engine
    exit 1
  fi
  echo "  Health check attempt ${RETRIES}/${MAX_RETRIES}..."
  sleep 5
done

echo "Health check passed."

# Clean up old images (keep last 3)
echo "Cleaning up old images..."
docker image prune -f --filter "until=168h" || true

echo "=== Deployment complete ==="
echo "Image: ${ECR_REPO}:${IMAGE_TAG}"
echo "Environment: ${ENVIRONMENT}"
