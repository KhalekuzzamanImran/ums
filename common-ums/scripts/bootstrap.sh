#!/bin/sh
set -eu
python backend/manage.py makemigrations
python backend/manage.py migrate
python backend/manage.py configure_timescale
python backend/manage.py check
