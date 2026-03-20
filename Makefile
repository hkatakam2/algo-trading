.PHONY: help install install-dev venv run test test-unit test-integration test-e2e \
        lint format type-check pre-commit-install pre-commit-run clean \
        docker-build docker-up docker-down docker-logs docker-ps load-test-api \
        go-live-checklist test-risk-limits

PYTHON := python3
VENV := .venv
PIP := $(VENV)/bin/pip
PY := $(VENV)/bin/python
PYTEST := $(VENV)/bin/pytest
RUFF := $(VENV)/bin/ruff
BLACK := $(VENV)/bin/black
MYPY := $(VENV)/bin/mypy

# Default target
help:
	@echo "Algo Trading System — Available Make Targets"
	@echo ""
	@echo "  Setup:"
	@echo "    venv              Create virtual environment"
	@echo "    install           Install production dependencies"
	@echo "    install-dev       Install all dependencies (including dev)"
	@echo "    pre-commit-install  Install pre-commit hooks"
	@echo ""
	@echo "  Development:"
	@echo "    run               Run the trading engine (paper mode)"
	@echo "    lint              Run ruff linter"
	@echo "    format            Run black formatter"
	@echo "    type-check        Run mypy type checker"
	@echo "    pre-commit-run    Run all pre-commit hooks on staged files"
	@echo ""
	@echo "  Testing:"
	@echo "    test              Run all tests"
	@echo "    test-unit         Run unit tests only"
	@echo "    test-integration  Run integration tests (requires Docker)"
	@echo "    test-e2e          Run E2E tests (requires Alpaca paper account)"
	@echo ""
	@echo "  Docker:"
	@echo "    docker-build      Build Docker images"
	@echo "    docker-up         Start all services (detached)"
	@echo "    docker-down       Stop and remove all services"
	@echo "    docker-logs       Tail logs from all services"
	@echo "    docker-ps         Show running services"
	@echo ""
	@echo "  Load Testing:"
	@echo "    load-test-api     Run API load test (requires k6)"
	@echo ""
	@echo "  Go-Live:"
	@echo "    go-live-checklist Run automated go-live readiness checks"
	@echo "    test-risk-limits  Run all risk limit verification tests"
	@echo ""
	@echo "  Maintenance:"
	@echo "    clean             Remove build artifacts and caches"

venv:
	$(PYTHON) -m venv $(VENV)
	$(PIP) install --upgrade pip setuptools wheel

install: venv
	$(PIP) install -e .

install-dev: venv
	$(PIP) install -e ".[dev]"

pre-commit-install: install-dev
	$(VENV)/bin/pre-commit install

run:
	$(PY) -m algo_trading

lint:
	$(RUFF) check src/ tests/

format:
	$(BLACK) src/ tests/
	$(RUFF) check --select I --fix src/ tests/

type-check:
	$(MYPY) src/

pre-commit-run:
	$(VENV)/bin/pre-commit run

test:
	$(PYTEST)

test-unit:
	$(PYTEST) -m unit

test-integration:
	$(PYTEST) -m integration

test-e2e:
	$(PYTEST) -m e2e

docker-build:
	docker compose build

docker-up:
	docker compose up -d

docker-down:
	docker compose down

docker-logs:
	docker compose logs -f

docker-ps:
	docker compose ps

load-test-api:
	API_BASE_URL=$${API_BASE_URL:-https://localhost} \
	API_INSECURE=$${API_INSECURE:-true} \
	k6 run -e API_BASE_URL=$$API_BASE_URL -e API_INSECURE=$$API_INSECURE load_tests/api_mobile.k6.js

go-live-checklist:
	./scripts/go_live_checklist.sh

test-risk-limits:
	$(PYTEST) tests/unit/test_risk_limits_verification.py tests/unit/test_go_live_readiness.py -v

clean:
	rm -rf build/ dist/ *.egg-info/
	rm -rf .mypy_cache/ .ruff_cache/ .pytest_cache/
	rm -rf htmlcov/ coverage.xml .coverage
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
