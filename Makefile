PYTHON ?= $(shell command -v python3 2>/dev/null || command -v python 2>/dev/null || echo python)
VENV_DIR ?= .venv

ifeq ($(OS),Windows_NT)
	VENV_PY := $(VENV_DIR)/Scripts/python.exe
else
	VENV_PY := $(VENV_DIR)/bin/python
endif

.PHONY: setup data test eval traces demo clean

setup:
	$(PYTHON) -m venv $(VENV_DIR)
	$(VENV_PY) -m pip install --upgrade pip
	$(VENV_PY) -m pip install -r requirements.txt
	$(VENV_PY) -m pip install -e . --no-build-isolation

data:
	$(VENV_PY) scripts/generate_platform.py

test:
	$(VENV_PY) -m pytest -v

eval:
	$(VENV_PY) eval/run_eval.py

traces:
	$(VENV_PY) -m pulserca.eval.generate_traces

demo:
	$(VENV_PY) -m streamlit run ui/app.py

clean:
	rm -rf data/*.db data/logs/*.jsonl data/scenarios reports/*.md reports/*.json audit/*.jsonl approvals/*.json handoff/*.md
