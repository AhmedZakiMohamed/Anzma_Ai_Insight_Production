FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/connector-runner
COPY connectors/sdk ./connectors/sdk
COPY connectors/engine ./connectors/engine
COPY connectors/reference_rest ./connectors/reference_rest
COPY connectors/runner ./connectors/runner
USER 10001:10001
EXPOSE 18112
# Needs ANZMA_RUNNER_SECRET (refuses to start without it) and ANZMA_CONNECTOR_ALLOWED_ORIGINS. Internal network only: never publish this port;
# set ANZMA_RUNNER_BIND to the container's internal-network address (default 127.0.0.1 is reachable only inside the container).
ENTRYPOINT ["python", "-m", "connectors.runner"]
