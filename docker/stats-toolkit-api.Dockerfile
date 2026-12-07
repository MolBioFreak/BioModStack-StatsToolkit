ARG SOURCE_DATE_EPOCH=0
ARG BMS_STATS_SOURCE_REVISION
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder

ARG SOURCE_DATE_EPOCH
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}

WORKDIR /app
RUN python -m venv /opt/venv
COPY requirements-runtime.lock /app/requirements-runtime.lock
RUN /opt/venv/bin/pip install --only-binary=:all: --require-hashes -r /app/requirements-runtime.lock
COPY --chmod=0555 docker/initialize_stats_toolkit_volumes.py /app/docker/initialize_stats_toolkit_volumes.py
RUN /opt/venv/bin/pip check
RUN groupadd --system --gid 10001 bms-stats \
    && useradd --system --no-create-home --uid 10001 --gid bms-stats --shell /usr/sbin/nologin bms-stats
ARG BMS_STATS_SOURCE_REVISION
RUN case "$BMS_STATS_SOURCE_REVISION" in \
      (*[!0-9a-f]*|'') echo "invalid BMS_STATS_SOURCE_REVISION" >&2; exit 1 ;; \
    esac \
    && test "${#BMS_STATS_SOURCE_REVISION}" -eq 40
COPY --chown=10001:10001 src /app/src
RUN chmod -R a=rX /app/src \
    && mkdir -p /normalized/rootfs/app /normalized/rootfs/etc /normalized/rootfs/opt \
    && cp -a /app/src /normalized/rootfs/app/src \
    && cp -a /app/docker /normalized/rootfs/app/docker \
    && cp -a /opt/venv /normalized/rootfs/opt/venv \
    && cp -a /etc/group /etc/passwd /normalized/rootfs/etc/ \
    && find /normalized/rootfs -exec touch -h -d "@${SOURCE_DATE_EPOCH}" {} +

FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ARG SOURCE_DATE_EPOCH
ARG BMS_STATS_SOURCE_REVISION
LABEL org.opencontainers.image.revision="${BMS_STATS_SOURCE_REVISION}"
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH="/app/src" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BMS_STATS_BUILT_SOURCE_REVISION="${BMS_STATS_SOURCE_REVISION}"

COPY --from=builder /normalized/rootfs/ /
WORKDIR /app
USER 10001:10001
EXPOSE 18181
CMD ["uvicorn", "bms_stats_toolkit.app:app", "--host", "127.0.0.1", "--port", "18181"]
