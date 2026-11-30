# Tests need PostgreSQL: export DATABASE_URL=postgres://localhost/bountyboard (SQLite hides real races).
PYTHON ?= python
SETTINGS = --settings=config.settings.test

.PHONY: install lock test coverage stress mutation bench anomaly-matrix repro-before report-data measure require-postgres up down

install:
	$(PYTHON) -m pip install --require-hashes -r requirements-dev.lock

# Re-resolve the hashed lockfiles after editing requirements*.txt. Set UPGRADE=--upgrade to bump versions.
# Needs uv, which the lockfiles do not install: https://docs.astral.sh/uv/getting-started/installation/
lock:
	uv pip compile requirements.txt --universal --python-version 3.12 --generate-hashes $(UPGRADE) -o requirements.lock
	uv pip compile requirements-dev.txt --universal --python-version 3.12 --generate-hashes $(UPGRADE) -o requirements-dev.lock

# SQLite ignores row locks, so a run on it proves nothing about the races. ALLOW_SQLITE=1 overrides.
require-postgres:
	@$(PYTHON) scripts/require_postgres.py

test: require-postgres
	$(PYTHON) manage.py test $(SETTINGS) --noinput

# Scope, gate and omissions are in .coveragerc.
coverage: require-postgres
	$(PYTHON) -m coverage run manage.py test $(SETTINGS) --noinput
	@echo "Branch coverage of apps/ and config/, without tests and helpers, migrations, settings and wsgi/asgi:"
	$(PYTHON) -m coverage report

# Many processes at once, with and without row locks. STRESS=--quick takes about a minute.
stress: require-postgres
	$(PYTHON) scripts/stress.py $(STRESS)

# Strip each lock, constraint and rate limit and require the tests to fail.
mutation: require-postgres
	$(PYTHON) scripts/mutation_check.py

# Time the hot paths and count their queries, on a throwaway database. BENCH="--bounties 5000" to change.
bench: require-postgres
	$(PYTHON) scripts/bench.py $(BENCH)

# Seven deterministic interleavings with row locks, without them, and under stricter isolation.
anomaly-matrix: require-postgres
	$(PYTHON) scripts/anomaly_matrix.py $(MATRIX)

# The audit's findings, reproduced on the commit it audited. Installs into a temporary virtualenv.
repro-before: require-postgres
	$(PYTHON) scripts/repro_before.py

# Regenerate every number the report uses (about an hour). QUICK=1 is a smoke run that writes elsewhere.
report-data: require-postgres
	$(PYTHON) scripts/report_data.py $(if $(filter 1,$(QUICK)),--quick)

# Time a deployed instance. COLD=1 times only the first request after it slept.
measure:
	$(if $(filter-out 0 1,$(COLD)),$(error COLD must be 0 or 1))
	$(PYTHON) scripts/measure_instance.py --url "$(URL)" --location "$(LOCATION)" --network "$(NETWORK)" \
	  $(if $(filter 1,$(COLD)),--expect-cold)

# The app and its PostgreSQL in containers. Tests: docker compose run --rm app make test
up:
	docker compose up --build --detach --wait

down:
	docker compose down
