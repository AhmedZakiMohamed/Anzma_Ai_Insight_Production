# syntax=docker/dockerfile:1
# The React console, served by the app at /console.
FROM node:22-slim AS console
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend .
RUN npm run build


FROM python:3.11-slim


ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1


WORKDIR /app


# psycopg2-binary ships its own libpq, so no system packages are needed.
# `requests` is not in requirements.txt but seed_events.py / inject_scenarios
# helpers use it, so it is installed here for `docker compose run` use.
COPY requirements.txt .
RUN pip install --default-timeout=300 --retries=10 -r requirements.txt requests


COPY . .
COPY --from=console /build/dist /app/frontend/dist


# Test image only (docker-compose.test.yml sets INSTALL_PG_CLIENT=1): psql/pg_dump/pg_restore 16 to match the postgres:16 server.
ARG INSTALL_PG_CLIENT=0
RUN if [ "$INSTALL_PG_CLIENT" = 1 ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends ca-certificates curl gnupg lsb-release postgresql-common \
      && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
      && apt-get install -y --no-install-recommends postgresql-client-16 \
      && rm -rf /var/lib/apt/lists/*; \
    fi


RUN useradd --create-home appuser \
    && mkdir -p /var/lib/anzma-connectors \
    && chown -R appuser /app /var/lib/anzma-connectors
USER appuser


EXPOSE 8000


# Python-based healthcheck (no curl needed). /ready is 200 only while the database answers; /health is liveness only.
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/ready', timeout=4).status == 200 else 1)"


# app.main:asgi_app serves the FastAPI application and its plain HTTP routes,
# including /docs, /dashboard, and /health.
CMD ["uvicorn", "app.main:asgi_app", "--host", "0.0.0.0", "--port", "8000"]
