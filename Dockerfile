FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_DEBUG=False \
    ARK_DATA_DIR=/app/data \
    PORT=8472

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libjpeg62-turbo zlib1g libwebp7 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN chmod +x /app/entrypoint.sh \
    && mkdir -p /app/data/media /app/data/backups \
    && DJANGO_DEBUG=False DJANGO_SECRET_KEY=build-only-static-placeholder-key-0000 python manage.py collectstatic --noinput

EXPOSE 8472

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '8472'); urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz/', timeout=3)" || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
