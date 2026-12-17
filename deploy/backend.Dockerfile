# Data Lens backend image. Build from the repository root:
#   docker build -f deploy/backend.Dockerfile .
# The recommendations/artifacts catalog is copied as part of recommendations/.
FROM python:3.14-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

COPY requirements.txt /tmp/requirements.txt
# uv supplies uvx for the pinned AWS Documentation MCP default configuration.
RUN pip install --no-cache-dir -r /tmp/requirements.txt uv==0.8.22

FROM python:3.14-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    HOME=/tmp \
    UV_CACHE_DIR=/tmp/uv-cache \
    DATA_LENS_DOCUMENTATION_MCP_STDIO=default

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 datalens \
    && useradd --uid 10001 --gid 10001 --create-home --home-dir /home/datalens \
       --shell /usr/sbin/nologin datalens

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=datalens:datalens *.py ./
COPY --chown=datalens:datalens assessment ./assessment
COPY --chown=datalens:datalens recommendations ./recommendations

USER 10001:10001
EXPOSE 8000

# One Uvicorn process with its in-memory workflow; Nginx is the only exposed edge.
CMD ["python", "-m", "uvicorn", "integration_api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers", "--no-access-log"]
