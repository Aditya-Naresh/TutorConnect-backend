#!/usr/bin/env bash
# Render build command.
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py ensure_admin
if [ "$SEED_DEMO" = "True" ]; then python manage.py seed_demo || echo "seed_demo failed, continuing"; fi
