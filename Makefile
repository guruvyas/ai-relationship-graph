.PHONY: up down seed pipeline pipeline-all dashboard

PYTHON = .venv/bin/python
STREAMLIT = .venv/bin/streamlit

up:
	brew services start postgresql@15

down:
	brew services stop postgresql@15

seed:
	$(PYTHON) src/universe/seed.py

pipeline:
	$(PYTHON) scripts/run_pipeline.py

pipeline-all:
	$(PYTHON) scripts/run_pipeline.py --all

dashboard:
	$(STREAMLIT) run src/dashboard/app.py
