# osmcoastline over the OHM planet. Builds land-polygons-split-3857.zip with the
# OHM coastlines and loads it into the tiler DB. Also builds coastline-ohm.pmtiles
# for the coastline editor (scripts/build_pmtiles.sh).
# noble = Ubuntu 24.04 (Python 3.12)
FROM ubuntu:24.04
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates curl zip unzip jq \
    osmcoastline osmium-tool gdal-bin postgresql-client tippecanoe \
    python3 python3-venv \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir awscli==1.36.40 shapely==2.0.6 pyogrio==0.10.0 osmium==4.3.2 \
 && osmcoastline --version \
 && tippecanoe --version
ENV PATH=/opt/venv/bin:$PATH \
    DATA_DIR=/data
WORKDIR /app
COPY scripts/ /app/scripts/
RUN chmod +x /app/scripts/*.sh
CMD ["/app/scripts/run.sh"]
