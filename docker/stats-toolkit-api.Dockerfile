FROM python:3.10-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl r-base r-base-dev libcurl4-openssl-dev libssl-dev libxml2-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md /app/
COPY src /app/src
COPY docker/install_assay_r_packages.R /app/docker/install_assay_r_packages.R

RUN pip install --no-cache-dir .

ARG BMS_R_INSTALL_NCPUS=1
ENV BMS_R_INSTALL_NCPUS=${BMS_R_INSTALL_NCPUS}
RUN Rscript /app/docker/install_assay_r_packages.R || true

EXPOSE 18181
CMD ["uvicorn", "bms_stats_toolkit.app:app", "--host", "127.0.0.1", "--port", "18181"]
