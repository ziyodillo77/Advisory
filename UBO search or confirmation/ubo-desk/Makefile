PY ?= python3
setup:
	@$(PY) --version && cp -n .env.example .env || true
sync:
	$(PY) scripts/sync_datasets.py
sync-official:
	$(PY) scripts/sync_datasets.py --official-only
up:
	$(PY) server.py
test:
	$(PY) -m unittest discover -s tests -v
