POETRY ?= poetry

.PHONY: install install-postgres test test-postgres

install:
	$(POETRY) check --lock
	$(POETRY) install --sync

install-postgres:
	$(POETRY) check --lock
	$(POETRY) install --sync --extras postgres

test:
	$(POETRY) run pytest

test-postgres:
	$(POETRY) run python scripts/test_postgres.py
