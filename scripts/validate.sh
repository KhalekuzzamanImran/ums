#!/bin/sh
set -eu
python backend/manage.py check
python backend/manage.py makemigrations --check --dry-run
pytest
ruff check .
ruff format --check .
