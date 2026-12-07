.PHONY: install dev test lint fmt typecheck demo serve docker clean

install:
	pip install -e ".[anthropic]"

dev:
	pip install -e ".[dev,anthropic,mcp]"
	pre-commit install || true

test:
	pytest --cov=parallax --cov-report=term-missing

lint:
	ruff check src tests
	ruff format --check src tests

fmt:
	ruff check src tests --fix
	ruff format src tests

typecheck:
	mypy src

demo:
	parallax demo

serve:
	parallax serve

docker:
	docker build -t parallax .

clean:
	rm -rf dist build .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov *.db*
