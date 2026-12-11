.PHONY: test lint build-sandbox

PYTHON ?= python3

test:
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check .

build-sandbox:
	docker build -f agents/sandbox/Dockerfile.sandbox -t metric-patrol-sandbox:3.1 agents/sandbox
