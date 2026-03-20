#!/usr/bin/env bash
# go_live_checklist.sh — Automated go-live readiness verification.
#
# Checks everything that can be verified automatically before going live.
# Must be run from the project root directory.
#
# Usage: ./scripts/go_live_checklist.sh [--aws] [--skip-tests]
#
# Options:
#   --aws          Run AWS infrastructure checks (requires configured AWS CLI)
#   --skip-tests   Skip running the test suite (use if tests were just run)

set -euo pipefail

# ---- Parse arguments ----
RUN_AWS=false
RUN_TESTS=true
for arg in "$@"; do
    case "$arg" in
        --aws) RUN_AWS=true ;;
        --skip-tests) RUN_TESTS=false ;;
        *) echo "Unknown argument: $arg"; exit 1 ;;
    esac
done

# ---- Colors ----
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
BOLD='\033[1m'
NC='\033[0m'

pass_count=0
fail_count=0
warn_count=0
manual_count=0

check_pass()   { echo -e "  ${GREEN}✓${NC} $*"; ((pass_count++)); }
check_fail()   { echo -e "  ${RED}✗${NC} $*"; ((fail_count++)); }
check_warn()   { echo -e "  ${YELLOW}!${NC} $*"; ((warn_count++)); }
check_manual() { echo -e "  ${BLUE}?${NC} $* ${YELLOW}(manual verification required)${NC}"; ((manual_count++)); }

echo ""
echo -e "${BOLD}============================================${NC}"
echo -e "${BOLD}  Algo-Trading Go-Live Readiness Checklist${NC}"
echo -e "${BOLD}  $(date '+%Y-%m-%d %H:%M:%S')${NC}"
echo -e "${BOLD}============================================${NC}"
echo ""

# ============================================================
# SECTION 1: Configuration Verification
# ============================================================

echo -e "${BOLD}▸ Configuration${NC}"

# Check live.yaml exists
if [ -f "config/live.yaml" ]; then
    check_pass "config/live.yaml exists"
else
    check_fail "config/live.yaml missing"
fi

# Check live.yaml uses production Alpaca URL
if grep -q "https://api.alpaca.markets" config/live.yaml 2>/dev/null; then
    check_pass "Live config uses production Alpaca URL"
else
    check_fail "Live config does not use production Alpaca URL"
fi

# Check live.yaml has SIP data feed
if grep -q 'data_feed: "sip"' config/live.yaml 2>/dev/null; then
    check_pass "Live config uses SIP data feed"
else
    check_warn "Live config does not use SIP data feed (using IEX)"
fi

# Check trading is enabled in live config
if grep -q 'enabled: true' config/live.yaml 2>/dev/null; then
    check_pass "Trading enabled in live config"
else
    check_fail "Trading not enabled in live config"
fi

# Check notifications are enabled in live config
if grep -q 'notifications:' config/live.yaml 2>/dev/null && grep -q 'enabled: true' config/live.yaml 2>/dev/null; then
    check_pass "Notifications enabled in live config"
else
    check_warn "Notifications may not be enabled in live config"
fi

# Check secrets provider is AWS
if grep -q 'provider: "aws"' config/live.yaml 2>/dev/null; then
    check_pass "Secrets provider set to AWS"
else
    check_warn "Secrets provider not set to AWS in live config"
fi

# Check go-live ramp configs exist
for week in week1 week2 week3 week4; do
    if [ -f "config/golive_${week}.yaml" ]; then
        check_pass "Go-live ramp config: golive_${week}.yaml exists"
    else
        check_fail "Go-live ramp config: golive_${week}.yaml missing"
    fi
done

# Check week1 has reduced position sizes
if grep -q 'max_position_size_per_symbol: 5' config/golive_week1.yaml 2>/dev/null; then
    check_pass "Week 1 position size is 1/10th of live (5 shares)"
else
    check_fail "Week 1 position size not set to 1/10th"
fi

echo ""

# ============================================================
# SECTION 2: Code & Security Checks
# ============================================================

echo -e "${BOLD}▸ Security${NC}"

# No API keys in code
SECRETS_IN_CODE=$(grep -rn "APCA\|sk-\|pk_live\|sk_live\|api_key.*=.*['\"][A-Za-z0-9]" src/ config/ --include="*.py" --include="*.yaml" 2>/dev/null | grep -v "_env\|_ENV\|noqa\|credentials_env" | head -5 || true)
if [ -z "$SECRETS_IN_CODE" ]; then
    check_pass "No hardcoded API keys found in source code"
else
    check_fail "Possible hardcoded secrets in code: $SECRETS_IN_CODE"
fi

# No .env file committed
if git ls-files --error-unmatch .env 2>/dev/null; then
    check_fail ".env file is tracked by git"
else
    check_pass ".env file not tracked by git"
fi

# .env in .gitignore
if grep -q "\.env" .gitignore 2>/dev/null; then
    check_pass ".env listed in .gitignore"
else
    check_warn ".env not found in .gitignore"
fi

# Kill switch requires MFA
if grep -rq "mfa_totp" src/algo_trading/api/kill_switch.py 2>/dev/null; then
    check_pass "Kill switch API requires MFA/TOTP"
else
    check_fail "Kill switch API may not require MFA"
fi

# API requires authentication
if grep -rq "jwt\|Bearer\|auth" src/algo_trading/api/auth.py 2>/dev/null; then
    check_pass "API uses JWT authentication"
else
    check_fail "API authentication not found"
fi

# SSH hardening in Terraform
if grep -rq "PasswordAuthentication no" infra/ 2>/dev/null; then
    check_pass "SSH password authentication disabled in infra config"
else
    check_warn "SSH password auth hardening not found in infra config"
fi

check_manual "2FA enabled on AWS, GitHub, Alpaca, and email accounts"
check_manual "Have secondary device for access if primary phone unavailable"

echo ""

# ============================================================
# SECTION 3: Risk Management Verification
# ============================================================

echo -e "${BOLD}▸ Risk Management${NC}"

# Verify all 11 risk checks are in the pipeline
RISK_CHECKS=$(grep -c "_check_" src/algo_trading/risk/manager.py 2>/dev/null || echo "0")
if [ "$RISK_CHECKS" -ge 11 ]; then
    check_pass "Risk manager has $RISK_CHECKS risk check method references"
else
    check_fail "Risk manager has only $RISK_CHECKS risk check references (expected ≥11)"
fi

# Kill switch implementation exists
if [ -f "src/algo_trading/risk/kill_switch.py" ]; then
    check_pass "Kill switch service implemented"
else
    check_fail "Kill switch service missing"
fi

# Kill switch API endpoint exists
if [ -f "src/algo_trading/api/kill_switch.py" ]; then
    check_pass "Kill switch API endpoint exists"
else
    check_fail "Kill switch API endpoint missing"
fi

# Reconciliation config exists
if grep -q "reconciliation:" config/base.yaml 2>/dev/null; then
    check_pass "Position reconciliation configured"
else
    check_fail "Position reconciliation not configured"
fi

echo ""

# ============================================================
# SECTION 4: Test Suite
# ============================================================

echo -e "${BOLD}▸ Test Suite${NC}"

if [ "$RUN_TESTS" = true ]; then
    # Run risk limit verification tests
    echo "    Running risk limit verification tests..."
    if .venv/bin/pytest tests/unit/test_risk_limits_verification.py -v --tb=short -q 2>/dev/null; then
        check_pass "All risk limit verification tests pass"
    else
        check_fail "Risk limit verification tests failed"
    fi

    # Run full unit test suite
    echo "    Running full unit test suite..."
    if .venv/bin/pytest -m unit --tb=short -q 2>/dev/null; then
        check_pass "All unit tests pass"
    else
        check_fail "Unit tests failed"
    fi

    # Run linter
    echo "    Running linter..."
    if .venv/bin/ruff check src/ tests/ 2>/dev/null; then
        check_pass "Linter (ruff) passes"
    else
        check_fail "Linter (ruff) has errors"
    fi

    # Run type checker
    echo "    Running type checker..."
    if .venv/bin/mypy src/ 2>/dev/null; then
        check_pass "Type checker (mypy) passes"
    else
        check_warn "Type checker (mypy) has warnings"
    fi
else
    check_warn "Test suite skipped (--skip-tests)"
fi

echo ""

# ============================================================
# SECTION 5: Infrastructure
# ============================================================

echo -e "${BOLD}▸ Infrastructure${NC}"

# Docker Compose file exists
if [ -f "docker-compose.yml" ]; then
    check_pass "docker-compose.yml exists"
else
    check_fail "docker-compose.yml missing"
fi

# Dockerfile exists
if [ -f "Dockerfile" ]; then
    check_pass "Dockerfile exists"
else
    check_fail "Dockerfile missing"
fi

# Health check endpoints exist
if grep -q "/health/ready" src/algo_trading/health.py 2>/dev/null; then
    check_pass "Health check endpoints implemented (/health, /health/ready)"
else
    check_fail "Health check endpoints missing"
fi

# Watchdog service exists
if [ -d "src/algo_trading/watchdog" ]; then
    check_pass "Watchdog service implemented"
else
    check_fail "Watchdog service missing"
fi

# Terraform modules exist
TF_MODULES=$(ls -d infra/modules/*/ 2>/dev/null | wc -l | tr -d ' ')
if [ "$TF_MODULES" -ge 10 ]; then
    check_pass "Terraform modules: $TF_MODULES modules found"
else
    check_fail "Terraform modules: only $TF_MODULES found (expected ≥10)"
fi

# CI/CD workflows exist
if [ -f ".github/workflows/ci.yml" ] && [ -f ".github/workflows/deploy.yml" ]; then
    check_pass "CI/CD workflows configured (ci.yml, deploy.yml)"
else
    check_fail "CI/CD workflows missing"
fi

# Deploy workflow has market hours guard
if grep -q "market.hours\|trading.hours\|weekend\|market_open" .github/workflows/deploy.yml 2>/dev/null; then
    check_pass "Deploy workflow has market hours guard"
else
    check_warn "Deploy workflow may not have market hours guard"
fi

echo ""

# ============================================================
# SECTION 6: AWS Infrastructure (optional)
# ============================================================

if [ "$RUN_AWS" = true ]; then
    echo -e "${BOLD}▸ AWS Infrastructure${NC}"

    if command -v aws &>/dev/null; then
        # Run the existing verify script
        if [ -f "infra/scripts/verify.sh" ]; then
            echo "    Running AWS infrastructure verification..."
            if bash infra/scripts/verify.sh 2>/dev/null; then
                check_pass "AWS infrastructure verification passed"
            else
                check_fail "AWS infrastructure verification failed"
            fi
        else
            check_fail "infra/scripts/verify.sh not found"
        fi
    else
        check_fail "AWS CLI not installed"
    fi
    echo ""
fi

# ============================================================
# SECTION 7: Operational Readiness
# ============================================================

echo -e "${BOLD}▸ Operational Readiness${NC}"

# Emergency procedures doc exists
if [ -f "docs/emergency-procedures.md" ]; then
    check_pass "Emergency procedures document exists"
else
    check_fail "Emergency procedures document missing"
fi

# EOD report configured
if grep -q "eod_report:" config/base.yaml 2>/dev/null; then
    check_pass "EOD report configured in base config"
else
    check_fail "EOD report not configured"
fi

# Pre-market boot configured
if grep -q "pre_market_boot_minutes:" config/base.yaml 2>/dev/null; then
    check_pass "Pre-market boot schedule configured"
else
    check_fail "Pre-market boot not configured"
fi

# Post-market shutdown configured
if grep -q "post_market_shutdown_minutes:" config/base.yaml 2>/dev/null; then
    check_pass "Post-market shutdown schedule configured"
else
    check_fail "Post-market shutdown not configured"
fi

check_manual "Paper traded for at least 2 full weeks with zero bugs"
check_manual "Kill switch tested: manual (from mobile app) and automatic (from risk breach)"
check_manual "Reconciliation passes at end-of-day in paper mode"
check_manual "Pre-market boot sequence completes without intervention"
check_manual "Post-market shutdown and EOD report works"
check_manual "Mobile app connects, displays data, closes positions, triggers kill switch"
check_manual "Watchdog detects simulated engine failure and alerts"
check_manual "RDS Multi-AZ failover tested"
check_manual "Database backup and restore tested"
check_manual "Know exactly how to activate kill switch from phone"
check_manual "Know how to access Alpaca dashboard to close positions manually"
check_manual "Have Alpaca's support number saved"
check_manual "Account funded with money you can afford to lose"
check_manual "Daily loss limit won't ruin your month"
check_manual "Consulted tax professional"

echo ""

# ============================================================
# SECTION 8: Go-Live Ramp Plan
# ============================================================

echo -e "${BOLD}▸ Go-Live Ramp Plan${NC}"
echo ""
echo -e "  ${BOLD}Week 1:${NC} 1/10th position sizes (golive_week1.yaml)"
echo "         Max position: 5 shares | Max daily loss: \$50 | Max order: \$1,000"
echo ""
echo -e "  ${BOLD}Week 2:${NC} 1/4th position sizes (golive_week2.yaml)"
echo "         Max position: 12 shares | Max daily loss: \$125 | Max order: \$2,500"
echo ""
echo -e "  ${BOLD}Week 3:${NC} 1/2 position sizes (golive_week3.yaml)"
echo "         Max position: 25 shares | Max daily loss: \$250 | Max order: \$5,000"
echo ""
echo -e "  ${BOLD}Week 4+:${NC} Full position sizes (live.yaml)"
echo "         Max position: 50 shares | Max daily loss: \$500 | Max order: \$10,000"
echo ""
echo "  Criteria to advance: fills match expectations, P&L accurate,"
echo "  notifications work, reconciliation passes, zero bugs."
echo ""

# ============================================================
# Summary
# ============================================================

echo -e "${BOLD}============================================${NC}"
echo -e "  ${GREEN}${pass_count} passed${NC}  ${RED}${fail_count} failed${NC}  ${YELLOW}${warn_count} warnings${NC}  ${BLUE}${manual_count} manual${NC}"
echo -e "${BOLD}============================================${NC}"
echo ""

if [ "$fail_count" -gt 0 ]; then
    echo -e "${RED}${BOLD}NOT READY FOR GO-LIVE${NC} — $fail_count check(s) failed."
    echo "Fix all failures before proceeding."
    exit 1
fi

if [ "$warn_count" -gt 0 ]; then
    echo -e "${YELLOW}${BOLD}CONDITIONALLY READY${NC} — $warn_count warning(s) to review."
fi

if [ "$manual_count" -gt 0 ]; then
    echo -e "${BLUE}${BOLD}$manual_count item(s) require manual verification${NC} before going live."
fi

if [ "$fail_count" -eq 0 ] && [ "$warn_count" -eq 0 ]; then
    echo -e "${GREEN}${BOLD}ALL AUTOMATED CHECKS PASSED${NC}"
fi

echo ""
echo "Next steps:"
echo "  1. Complete all manual verification items above"
echo "  2. Deploy with 1/10th sizes: ALGO_GOLIVE_RAMP=week1"
echo "  3. Monitor for 1 week, then advance to week2"
echo "  4. Continue ramping per the schedule above"
echo ""
