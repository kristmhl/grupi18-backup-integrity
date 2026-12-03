# Replication package: "Trust but Verify" (Group 18, Topic 6C)
#
#   make all         reproduce every table and figure from the committed result CSVs (minutes, no Docker)
#   make experiment  re-run the whole experiment (needs Docker, many hours, see README)
#   make deps        pip install -r requirements.txt
#   make clean       delete generated tables and figures (never touches raw results)
#
# Windows: run from Git Bash, or install make (winget install GnuWin32.Make). Docker Desktop (WSL2) for `experiment`.

PY ?= python
COMPOSE = docker compose -f lab/docker-compose.yml
REPS ?= 1 2 3 4 5

.PHONY: all analysis deps experiment lab data backups corrupt verify objectlock measure clean help

all: analysis

help:
	@sed -n '1,10p' Makefile

deps:
	$(PY) -m pip install -r requirements.txt

# ---- Part 1: analysis from committed results (no Docker) ----------------------------------------
analysis:
	$(PY) analysis/cost.py
	$(PY) analysis/stats.py --check
	@echo "Done: data/results/cost_summary.csv, data/results/analysis/ (tables + figures)"

# ---- Part 2: full experiment (Docker) -------------------------------------------------------------
# Prerequisites: copy lab/.env.example to lab/.env and set passwords; Docker Desktop running.
experiment: lab data backups corrupt verify objectlock measure analysis

lab:
	$(COMPOSE) up -d --build

data:
	cd data && $(PY) load.py --db pg --chunks 60
	cd data && $(PY) load.py --db maria --chunks 60

backups:
	cd pipeline && $(PY) backup.py init
	cd pipeline && $(PY) backup.py batch --total 70
	cd pipeline && $(PY) backup.py labels
	cd pipeline && $(PY) integrity.py keygen
	cd pipeline && $(PY) integrity.py build

corrupt:
	cd harness && $(PY) corrupt.py run

# Five repetitions of each verification approach (results are appended to data/results/verify_*.csv)
verify:
	for r in $(REPS); do \
	  (cd pipeline && $(PY) integrity.py verify --rep $$r && $(PY) native.py --rep $$r && $(PY) restore.py --rep $$r) || exit 1; \
	done

objectlock:
	cd pipeline && $(PY) objectlock.py setup
	for r in $(REPS); do (cd pipeline && $(PY) objectlock.py run --rep $$r) || exit 1; done

measure:
	cd pipeline && $(PY) measure.py --n 5

clean:
	rm -rf data/results/analysis data/results/cost_summary.csv
