ARG BUILD_FROM=ghcr.io/home-assistant/aarch64-base-python:3.12-alpine3.20
FROM ${BUILD_FROM}

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src
COPY run.sh ./

RUN pip install --no-cache-dir --break-system-packages . \
    && chmod a+x /app/run.sh

CMD ["/app/run.sh"]
