.PHONY: install test e2e coverage clean

install:
	pip install -e ".[test]"

test:
	python3 -m pytest tests/ -q

e2e:
	python3 -m pytest tests/test_local_e2e.py -v

coverage:
	python3 -m pytest tests/ --cov=huobi --cov-report=term-missing

clean:
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache .coverage htmlcov
