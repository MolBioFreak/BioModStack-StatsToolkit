ARG SOURCE_DATE_EPOCH=0
ARG BMS_STATS_SOURCE_REVISION
FROM python:3.12-alpine3.23@sha256:601d3d3797e90e2534782e69c85fafb7971b43f24c7b1b079b7e48dd435e458d AS builder

ARG SOURCE_DATE_EPOCH
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}

WORKDIR /app
RUN apk add --no-cache g++ musl-dev
RUN python -m venv /opt/venv
COPY requirements-runtime.lock /app/requirements-runtime.lock
RUN CMAKE_BUILD_PARALLEL_LEVEL=4 /opt/venv/bin/pip install --require-hashes -r /app/requirements-runtime.lock
COPY --chmod=0555 scripts/sanitize_installed_distributions.py /app/scripts/sanitize_installed_distributions.py
COPY --chmod=0555 docker/initialize_stats_toolkit_volumes.py /app/docker/initialize_stats_toolkit_volumes.py
RUN /opt/venv/bin/python /app/scripts/sanitize_installed_distributions.py sanitize /opt/venv/lib/python3.12/site-packages \
    && /opt/venv/bin/python /app/scripts/sanitize_installed_distributions.py verify /opt/venv/lib/python3.12/site-packages \
    && /opt/venv/bin/python /app/scripts/sanitize_installed_distributions.py verify-records /opt/venv/lib/python3.12/site-packages \
    && /opt/venv/bin/pip check
RUN addgroup -S -g 10001 bms-stats \
    && adduser -S -D -H -u 10001 -G bms-stats -s /sbin/nologin bms-stats
ARG BMS_STATS_SOURCE_REVISION
RUN case "$BMS_STATS_SOURCE_REVISION" in \
      (*[!0-9a-f]*|'') echo "invalid BMS_STATS_SOURCE_REVISION" >&2; exit 1 ;; \
    esac \
    && test "${#BMS_STATS_SOURCE_REVISION}" -eq 40
COPY --chown=10001:10001 src /app/src
RUN chmod -R a=rX /app/src \
    && mkdir -p /normalized/rootfs/app /normalized/rootfs/etc /normalized/rootfs/opt /normalized/rootfs/usr/lib \
    && cp -a /app/src /normalized/rootfs/app/src \
    && cp -a /app/scripts /normalized/rootfs/app/scripts \
    && cp -a /app/docker /normalized/rootfs/app/docker \
    && cp -a /opt/venv /normalized/rootfs/opt/venv \
    && cp -a /usr/lib/libstdc++.so.6* /usr/lib/libgcc_s.so.1 /normalized/rootfs/usr/lib/ \
    && cp -a /etc/group /etc/passwd /normalized/rootfs/etc/ \
    && find /normalized/rootfs -exec touch -h -d "@${SOURCE_DATE_EPOCH}" {} +

FROM python:3.12-alpine3.23@sha256:601d3d3797e90e2534782e69c85fafb7971b43f24c7b1b079b7e48dd435e458d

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
