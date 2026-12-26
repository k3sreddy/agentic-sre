PYTHON ?= python3.14
POETRY ?= poetry
COMPOSE ?= docker compose

.DEFAULT_GOAL := help

.PHONY: help install format lint typecheck test check run up down logs

help: ## Show available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "%-12s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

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
