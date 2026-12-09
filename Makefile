.PHONY: install test check

install:
	./scripts/bootstrap.sh

test:
	@if [ -x .venv/bin/pytest ]; then \
		.venv/bin/pytest -q; \
	else \
		python3 -m pytest -q; \
	fi

check:
	@if [ -x .venv/bin/python ]; then \
		.venv/bin/python -m gb bootstrap --check; \
	else \
		python3 -m gb bootstrap --check; \
	fi
