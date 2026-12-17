FROM python:3.15-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:${PATH}"

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9,source=/uv,target=/bin/uv \
    uv sync --locked --no-build --no-dev --no-cache --python /usr/local/bin/python

COPY manage.py entrypoint.sh ./
COPY config ./config
COPY tracker ./tracker
COPY templates ./templates
COPY static ./static
COPY locale ./locale
COPY deploy ./deploy

RUN addgroup --system pybehaviorlog \
    && adduser --system --ingroup pybehaviorlog pybehaviorlog \
    && mkdir -p /app/staticfiles /app/media \
    && install -d -m 700 -o pybehaviorlog -g pybehaviorlog /var/lib/pybehaviorlog \
    && chmod +x /app/entrypoint.sh \
    && chown -R pybehaviorlog:pybehaviorlog /app

USER pybehaviorlog

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=5 CMD python -c "import json, os, sys, urllib.request; port=os.getenv('PORT', '8000'); data=json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/health/', timeout=3)); sys.exit(0 if data.get('status') == 'ok' else 1)"

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["sh", "-c", "granian --interface asgi --host 0.0.0.0 --port ${PORT:-8000} --workers ${GRANIAN_WORKERS:-2} --blocking-threads ${GRANIAN_BLOCKING_THREADS:-1} config.asgi:application"]
