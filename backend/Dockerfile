FROM ghcr.io/astral-sh/uv:0.13.5 AS uv
FROM public.ecr.aws/docker/library/python:3.15.3-slim-trixie@sha256:3d798c82cc312c95993cb79b1b22b02c838fc5fa6f43beb5cffe75d067cadc4e AS codecs
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg imagemagick libheif-plugin-libde265 util-linux && rm -rf /var/lib/apt/lists/*

FROM codecs AS codec
RUN install -d -o 10001 -g 10001 -m 0750 /run/tendr-codec
WORKDIR /app
COPY tendr/media_formats.py tendr/codec.py ./tendr/
USER 10001:10001
CMD ["python", "-B", "-m", "tendr.codec"]

FROM codecs AS backend
COPY --from=uv /uv /uvx /usr/local/bin/
RUN apt-get update && apt-get install -y --no-install-recommends libpq5 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/tendr
COPY pyproject.toml uv.lock ./
RUN uv sync --locked
COPY . .
