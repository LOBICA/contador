POETRY ?= poetry

.PHONY: install install-postgres format format-check lint test test-postgres smoke-wheel validate

install:
	$(POETRY) check --lock
	$(POETRY) install --sync

install-postgres:
	$(POETRY) check --lock
	$(POETRY) install --sync --extras postgres

test:
	$(POETRY) run pytest

test-postgres:
	$(POETRY) run python scripts/test_postgres.py --poetry "$(POETRY)"

format:
	$(POETRY) run black --workers 1 contador tests scripts examples
	$(POETRY) run isort contador tests scripts examples

format-check:
	$(POETRY) run black --check --workers 1 contador tests scripts examples
	$(POETRY) run isort --check-only contador tests scripts examples

lint:
	$(POETRY) run flake8 contador tests scripts examples

smoke-wheel:
	$(POETRY) run python scripts/smoke_wheel.py --poetry "$(POETRY)"

validate: format-check lint test smoke-wheel
