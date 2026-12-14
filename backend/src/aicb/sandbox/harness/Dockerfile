# Sandbox image for executing untrusted candidate code.
# Build:  docker build -t aicb-sandbox:latest backend/src/aicb/sandbox/harness
#
# The image contains only the Python standard library plus the harness. No package
# manager caches, no compilers, no network tools are added. The container is started
# by the worker with --network none, --read-only, --cap-drop ALL, no-new-privileges,
# cgroup memory/CPU/pids limits and a non-root user (see aicb/sandbox/docker_executor.py).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0

RUN groupadd --system --gid 10001 sandbox \
 && useradd --system --uid 10001 --gid sandbox --no-create-home --shell /usr/sbin/nologin sandbox \
 && rm -rf /var/lib/apt/lists/* /root/.cache

COPY aicb_harness.py aicb_support.py /opt/aicb/
RUN chown -R root:root /opt/aicb && chmod 0755 /opt/aicb && chmod 0444 /opt/aicb/*.py

USER 10001:10001
WORKDIR /tmp
ENTRYPOINT ["python", "-I", "-B", "/opt/aicb/aicb_harness.py"]
