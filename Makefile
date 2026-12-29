PYTHON ?= python3.14
POETRY ?= poetry
COMPOSE ?= docker compose

.DEFAULT_GOAL := help

.PHONY: help install format lint typecheck test check run up down logs helm-lint terraform-check ansible-check ollama-up jenkins-up monitoring-up

help: ## Show available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "%-14s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Create the local virtualenv and install locked dependencies
	$(POETRY) env use $(PYTHON)
	$(POETRY) install

format: ## Format Python code and apply safe lint fixes
	$(POETRY) run ruff format .
	$(POETRY) run ruff check --fix .

lint: ## Check linting and formatting
	$(POETRY) run ruff check .
	$(POETRY) run ruff format --check .

typecheck: ## Run strict static type checks
	$(POETRY) run mypy src

test: ## Run tests with coverage
	$(POETRY) run pytest

check: lint typecheck test ## Run all quality gates

run: ## Run the API locally using settings from the environment
	$(POETRY) run python -m agentic_sre.api.main

up: ## Build and start the API with Docker Compose
	$(COMPOSE) up --build -d

down: ## Stop Docker Compose services
	$(COMPOSE) down

logs: ## Follow API container logs
	$(COMPOSE) logs -f api

helm-lint: ## Lint and render the local Helm chart
	helm lint --strict infrastructure/helm/agentic-sre
	helm template agentic-sre infrastructure/helm/agentic-sre >/dev/null

terraform-check: ## Check Terraform formatting and validate (after terraform init)
	cd infrastructure/terraform && terraform fmt -check -recursive && terraform validate

ansible-check: ## Run the local-only readiness verification playbook
	cd automation/ansible && ansible-playbook -i inventory/hosts.ini site.yml

ollama-up: ## Start the optional local Ollama server (compose profile: ollama)
	$(COMPOSE) --profile ollama up -d ollama

jenkins-up: ## Build and start the local Jenkins sandbox (compose profile: jenkins)
	$(COMPOSE) --profile jenkins up --build -d jenkins

monitoring-up: ## Start the optional local Prometheus + Grafana stack (compose profile: monitoring)
	$(COMPOSE) --profile monitoring up -d
