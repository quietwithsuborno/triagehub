FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run the app as a normal user, not root (8K, A6). If someone ever breaks in
# through the app, they get this user's few rights, not full control of the
# container. Packages above were installed as root, which the app only reads.
RUN useradd --create-home --uid 1000 app
USER app

EXPOSE 8000

CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
