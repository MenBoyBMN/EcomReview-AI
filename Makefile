# Makefile for EcomReview AI (Pure Backend API Operations)

ifeq ($(OS),Windows_NT)
    PYTHON ?= .venv/Scripts/python.exe
    PYTEST ?= .venv/Scripts/pytest.exe
else
    PYTHON ?= .venv/bin/python
    PYTEST ?= .venv/bin/pytest
endif

.PHONY: help api test lint frontend-dev frontend-build docker-up docker-down

help:
	@echo "EcomReview AI - Production Commands:"
	@echo "  make api             - Start FastAPI backend on port 8000"
	@echo "  make test            - Run full Pytest production test suite"
	@echo "  make lint            - Run Ruff linter and format check"
	@echo "  make frontend-dev    - Start React Vite dev server on port 5173"
	@echo "  make frontend-build  - Build production React bundle"
	@echo "  make docker-up       - Launch Docker Compose stack (db, redis, api, worker, frontend)"
	@echo "  make docker-down     - Stop Docker Compose stack"

api:
	$(PYTHON) -m uvicorn ecomreview.api.main:app --host 0.0.0.0 --port 8000 --reload

test:
	$(PYTEST) -v

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format . --check

frontend-dev:
	npm --prefix frontend run dev

frontend-build:
	npm --prefix frontend run build

docker-up:
	docker compose up --build -d

docker-down:
	docker compose down

# CreBy: MenBoyBMN
