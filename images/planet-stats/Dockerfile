FROM public.ecr.aws/docker/library/python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    UV_LINK_MODE=copy \
    PATH="/root/.local/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git bash \
        s3cmd osmium-tool \
        libgeos-c1v5 libproj25 libexpat1 \
        build-essential libgeos-dev libproj-dev libexpat1-dev libbz2-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

RUN curl -LsSf https://astral.sh/uv/install.sh | sh

WORKDIR /app

ENV GITSHA_PLANET_STATS=b3ae7cbe15ec215f179ba2b22225eed5c6530e32
RUN git clone https://github.com/OpenHistoricalMap/ohm-planet-stats.git /app && git checkout $GITSHA_PLANET_STATS
RUN uv sync --frozen || uv sync

COPY start.sh /app/start.sh
RUN chmod +x /app/start.sh /app/*.sh

ENTRYPOINT ["/bin/bash", "-c"]
CMD ["/app/start.sh"]
