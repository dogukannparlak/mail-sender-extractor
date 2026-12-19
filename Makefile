PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
.PHONY: run demo test

run:
	$(PYTHON) app.py

demo:
	DEMO=1 $(PYTHON) app.py

test:
	$(PYTHON) -m pytest -q
