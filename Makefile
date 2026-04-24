.PHONY: help bootstrap lint lint-skills lint-python test test-skills clean \
        stack-up stack-down stack-logs status temporal-ui

help:
	@echo "cowork-integration-platform — common commands"
	@echo ""
	@echo "  make bootstrap      Create .venv, install deps, copy .env"
	@echo "  make stack-up       Start Temporal + Postgres + MinIO via Docker"
	@echo "  make stack-down     Stop the local dev stack"
	@echo "  make stack-logs     Tail logs from the stack"
	@echo "  make status         Show health of the stack"
	@echo "  make temporal-ui    Open Temporal Web UI in your browser"
	@echo ""
	@echo "  make lint           Lint everything (skills + Python)"
	@echo "  make lint-skills    Validate every skill folder"
	@echo "  make lint-python    Ruff + mypy over src/ and tests/"
	@echo "  make test           Run the test suite"
	@echo ""
	@echo "  make clean          Remove caches and build artifacts"

bootstrap:
	./scripts/bootstrap.sh

stack-up:
	docker compose up -d
	@echo "Temporal UI:   http://localhost:8233"
	@echo "MinIO console: http://localhost:9001  (user: admin / pass: admin123)"
	@echo "Postgres:      localhost:5432  (user: cowork / pass: cowork / db: audit)"

stack-down:
	docker compose down

stack-logs:
	docker compose logs -f --tail=100

status:
	@docker compose ps
	@echo ""
	@echo "--- health ---"
	@curl -sf http://localhost:8233 > /dev/null && echo "Temporal UI:   OK" || echo "Temporal UI:   DOWN"
	@curl -sf http://localhost:9000/minio/health/live > /dev/null && echo "MinIO:         OK" || echo "MinIO:         DOWN"
	@docker exec cowork-postgres pg_isready -U cowork -d audit > /dev/null 2>&1 && echo "Postgres:      OK" || echo "Postgres:      DOWN"

temporal-ui:
	@python3 -c "import webbrowser; webbrowser.open('http://localhost:8233')"

lint: lint-skills lint-python

lint-skills:
	.venv/bin/python scripts/validate_skills.py skills/

lint-python:
	.venv/bin/ruff check src/ tests/ scripts/
	.venv/bin/mypy src/

test:
	.venv/bin/pytest

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache build dist *.egg-info
	find . -type d -name __pycache__ -exec rm -rf {} +
