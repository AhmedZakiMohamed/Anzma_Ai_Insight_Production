# syntax=docker/dockerfile:1
# Anzma connector runtime: `python -m connectors.runtime`. Adapters -> this runtime -> Core's ingestion API (HTTP only).
# Imports nothing from app/ and carries no Core code. Build context: the repository root.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /opt/anzma

# Third-party code the shipped adapters need: EBO EWS (zeep, requests) and PostgreSQL (psycopg). Core, the SDK and the other adapters use the standard library.
COPY connectors/ebo_ews/requirements.txt ./ebo-requirements.txt
COPY connectors/postgres/requirements.txt ./postgres-requirements.txt
RUN pip install --default-timeout=300 --retries=10 -r ebo-requirements.txt -r postgres-requirements.txt

COPY connectors/sdk ./connectors/sdk
COPY connectors/engine ./connectors/engine
COPY connectors/runtime ./connectors/runtime
COPY connectors/reference_rest ./connectors/reference_rest
COPY connectors/bacnet_ip ./connectors/bacnet_ip
COPY connectors/mqtt ./connectors/mqtt
COPY connectors/ebo_ews ./connectors/ebo_ews
COPY connectors/postgres ./connectors/postgres
# reference_rest imports the shared peer-address guard from the probe runner.
COPY connectors/runner ./connectors/runner

# Mount points: instance files (read-only), durable state (writable, persistent) and secret files (read-only, one file per reference).
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin anzma \
    && mkdir -p /etc/anzma-runtime/instances /etc/anzma-runtime/ca /var/lib/anzma-runtime/state /run/anzma-secrets \
    && chown -R 10001:10001 /var/lib/anzma-runtime /etc/anzma-runtime /run/anzma-secrets \
    && chmod 700 /run/anzma-secrets
USER 10001:10001

# The operator surface binds to 127.0.0.1 by default (reachable only inside the container). Never publish its port.
# Needs ANZMA_RUNTIME_CONFIG_DIR, ANZMA_RUNTIME_STATE_DIR and ANZMA_CORE_URL (see docs/RUNTIME_DEPLOYMENT.md); it refuses to start without them.
EXPOSE 18113
# Operator TLS on: https first, certificate not verified because the target is always this container's own loopback; otherwise plain http.
# (With client-certificate verification the probe has no client certificate, so use a different health mechanism there.)
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os,ssl,urllib.request; urllib.request.urlopen('https://127.0.0.1:%s/livez' % os.environ.get('ANZMA_RUNTIME_PORT','18113'), timeout=3, context=ssl._create_unverified_context()).read()" \
     || python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/livez' % os.environ.get('ANZMA_RUNTIME_PORT','18113'), timeout=3).read()"
ENTRYPOINT ["python", "-m", "connectors.runtime"]
