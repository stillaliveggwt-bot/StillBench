# Shared layer for every task: Python from Docker Hub, an ordinary user, no pip copy that a test could pick up by accident.
ARG PY
FROM python:${PY}-bookworm
RUN pip uninstall -y -q setuptools wheel pip 2>/dev/null || true
RUN useradd -m -u 1000 dev && mkdir /work /opt/venv && chown dev:dev /work /opt/venv \
 && git config --system user.name dev && git config --system user.email dev@localhost && git config --system init.defaultBranch main
ENV VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:/usr/local/bin:/usr/bin:/bin PYTEST_XDIST_AUTO_NUM_WORKERS=2
USER dev
WORKDIR /work
