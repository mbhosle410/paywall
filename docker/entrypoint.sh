#!/bin/sh
# Web container start: migrate, make sure the plans exist, collect static files
# for Nginx, then start Gunicorn. Celery containers skip straight to their command.
set -e
if [ "$1" = "web" ]; then
  python manage.py migrate --noinput
  python manage.py seed_plans
  python manage.py collectstatic --noinput --verbosity 0
  exec gunicorn config.wsgi:application -c gunicorn.conf.py
fi
exec "$@"
