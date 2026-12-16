# osmcoastline over the OHM planet, from OpenHistoricalMap/ohm-coastline-processor.
# Builds land-polygons-split-3857.zip with the OHM coastlines and loads it into the tiler DB.
# Also builds coastline-ohm.pmtiles for the coastline editor (scripts/build_pmtiles.sh).
# To deploy a new version, change PROCESSOR_SHA.
# noble = Ubuntu 24.04 (Python 3.12)
FROM ubuntu:24.04
ARG PROCESSOR_REPO=https://github.com/OpenHistoricalMap/ohm-coastline-processor.git
ARG PROCESSOR_SHA=0f2b9bc7dc139baf6daeb6c5a7b6de19cd997c53
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates curl git zip unzip jq \
    osmcoastline osmium-tool gdal-bin postgresql-client tippecanoe \
    python3 python3-venv \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir awscli==1.36.40 shapely==2.0.6 pyogrio==0.10.0 osmium==4.3.2 \
 && osmcoastline --version \
 && tippecanoe --version
ENV PATH=/opt/venv/bin:$PATH \
    DATA_DIR=/data \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /src
RUN git init --quiet \
 && git fetch --quiet --depth 1 ${PROCESSOR_REPO} ${PROCESSOR_SHA} \
 && git checkout --quiet FETCH_HEAD
# fail the build if the tests fail
RUN python3 tests/test_coastline_features.py > /dev/null \
 && python3 tests/test_dated_coastlines.py > /dev/null
WORKDIR /app
RUN cp -r /src/scripts /app/scripts \
 && echo "${PROCESSOR_SHA}" > /app/processor-version \
 && rm -rf /src \
 && chmod +x /app/scripts/*.sh
CMD ["/app/scripts/run.sh"]
