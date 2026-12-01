# YT-DL App web service. Build:  docker build -t yt-dl-app .
# Run:    docker run --rm -p 8080:8080 -e YTDL_ACCESS_TOKEN=change-me -v ytdl-data:/data yt-dl-app
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    YTDL_DATA_DIR=/data/state \
    YTDL_DOWNLOAD_DIR=/data/downloads

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
# yt-dlp[default] + the official Deno binary (JS runtime YouTube extraction needs) come in as dependencies.
RUN pip install ".[web]"

RUN useradd --create-home --uid 10001 ytdl \
    && mkdir -p /data/state /data/downloads \
    && chown -R ytdl:ytdl /data
USER ytdl

VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"

ENTRYPOINT ["tini", "--", "ytdl"]
CMD ["web", "--host", "0.0.0.0", "--port", "8080"]
