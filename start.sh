#!/bin/sh
# How the image starts on a server (8O). Render's free plan has no separate
# "run before deploy" step, so every start first brings the database up to
# date. Both commands do nothing when there is nothing to do.
set -e  # stop at the first failing command, never start a half-ready app

python manage.py migrate --noinput
python manage.py createcachetable
# Logging out puts refresh tokens on a blacklist (8M), and every login adds
# a row. Remove the rows of tokens that have expired anyway, so the tables
# do not grow forever. Render's free plan has no shell, so it runs here, at
# every start; with nothing to remove it does nothing.
python manage.py flushexpiredtokens

# exec: gunicorn takes this shell's place, so it gets the stop signal itself
# and shuts down cleanly. PORT: Render says which port to listen on; 8000 on
# our own computers. Workers: WEB_CONCURRENCY (gunicorn reads it itself).
exec gunicorn config.wsgi:application \
    --bind "0.0.0.0:${PORT:-8000}" \
    --timeout 120 \
    --access-logfile -
