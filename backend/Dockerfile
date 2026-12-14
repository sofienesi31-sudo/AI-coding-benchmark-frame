# API and worker image. Build context: the repository root.
#   docker build -f backend/Dockerfile --target api    -t aicb-api .
#   docker build -f backend/Dockerfile --target worker -t aicb-worker .
#
# Candidate code is never executed in these images: the worker starts a separate,
# locked-down sandbox container (backend/src/aicb/sandbox/harness/Dockerfile) per job.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    AICB_DATASET_DIR=/app/dataset \
    HOME=/tmp

RUN groupadd --system --gid 10010 aicb \
 && useradd --system --uid 10010 --gid aicb --no-create-home --shell /usr/sbin/nologin aicb

WORKDIR /app
COPY backend/pyproject.toml backend/README.md backend/
COPY backend/src backend/src
RUN pip install ./backend && rm -rf /root/.cache
COPY dataset/tasks dataset/tasks
COPY dataset/compiled dataset/compiled

FROM base AS api
USER aicb
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2).status == 200 else 1)"
CMD ["sh", "-c", "aicb db init && exec aicb serve --host 0.0.0.0 --port 8000"]

FROM base AS worker
# Only the docker CLI is added; the daemon is reached through DOCKER_HOST.
COPY --from=docker:27-cli /usr/local/bin/docker /usr/local/bin/docker
USER aicb
CMD ["aicb", "worker"]
