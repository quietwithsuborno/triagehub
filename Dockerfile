FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Gather all CSS and JavaScript into /app/staticfiles for WhiteNoise (8L).
# settings.py needs these four values to load, but collectstatic never uses
# the database, so placeholders do; they exist only for this one command and
# are not kept in the image. Runs as root, before USER app, so it can write.
RUN SECRET_KEY=collectstatic-only DB_NAME=none DB_USER=none DB_PASSWORD=none \
    python manage.py collectstatic --noinput

# Run the app as a normal user, not root (8K, A6). If someone ever breaks in
# through the app, they get this user's few rights, not full control of the
# container. Packages above were installed as root, which the app only reads.
RUN useradd --create-home --uid 1000 app
USER app

EXPOSE 8000

# Production server (8K). Django says runserver is only for development: it
# has not been checked for safety or speed. Gunicorn runs workers; the number
# comes from WEB_CONCURRENCY (default 1). --timeout 120 because an AI answer
# can take longer than the default 30 seconds. "-" sends logs to the screen.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", \
     "--timeout", "120", "--access-logfile", "-"]
