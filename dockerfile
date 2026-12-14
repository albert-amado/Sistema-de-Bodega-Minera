# Build Python dependencies separately so compilers are excluded from runtime.
FROM python:3.12-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --prefix=/install -r requirements.txt

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=core.settings

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app app \
    && mkdir -p /data/media \
    && chown -R app:app /data

WORKDIR /app
COPY --from=builder /install /usr/local
COPY --chown=app:app . .

RUN mkdir -p /app/staticfiles /app/media \
    && python manage.py makemigrations almacen chatbot configuracion herramienta prestamo usuario --noinput \
    && python manage.py collectstatic --noinput \
    && chown -R app:app /app

USER app
EXPOSE 8000

CMD ["sh", "-c", "python manage.py migrate --noinput && if python -c 'import django; django.setup(); from usuario.models import Usuario; raise SystemExit(0 if Usuario.objects.exists() else 1)'; then echo 'DB already populated'; else python scrips_de_revision/poblar_bd_completo.py; fi && exec gunicorn --bind 0.0.0.0:${PORT:-8000} --workers ${GUNICORN_WORKERS:-3} --timeout ${GUNICORN_TIMEOUT:-120} --access-logfile - --error-logfile - core.wsgi:application"]
