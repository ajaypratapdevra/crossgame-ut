.PHONY: install test lint reproduce demo serve

install:
	pip install -e ".[dev]" tabulate

test:
	pytest

lint:
	ruff check .

reproduce:
	ut-sim reproduce --out docs

demo:
	python examples/demo_two_games.py

serve:
	UT_ADMIN_KEY=$${UT_ADMIN_KEY:-dev-admin-key} ut-ledger --db ut_ledger.db --port 8000
