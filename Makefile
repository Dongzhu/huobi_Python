PYTHON ?= $(shell if [ -x .venv/bin/python ]; then echo .venv/bin/python; else echo python3; fi)

.PHONY: venv install test e2e coverage clean

venv:
	python3 -m venv .venv
	.venv/bin/python -m pip install --upgrade pip
	.venv/bin/python -m pip install -e ".[test]"

install:
	$(PYTHON) -m pip install -e ".[test]"

test:
	$(PYTHON) -m pytest tests/ -q

e2e:
	$(PYTHON) -m pytest tests/test_local_e2e.py tests/test_websocket_tls_e2e.py -v

coverage:
	$(PYTHON) -m pytest tests/ --cov=huobi --cov-report=term-missing

clean:
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache .coverage htmlcov
