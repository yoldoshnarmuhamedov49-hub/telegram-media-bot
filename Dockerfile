FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DENO_NO_UPDATE_CHECK=1

ARG DENO_VERSION=2.9.8
ARG TARGETARCH

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        nodejs \
        ca-certificates \
        curl \
        unzip \
    && rm -rf /var/lib/apt/lists/* \
    && case "${TARGETARCH:-amd64}" in \
        amd64) deno_arch="x86_64-unknown-linux-gnu" ;; \
        arm64) deno_arch="aarch64-unknown-linux-gnu" ;; \
        *) echo "Unsupported architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
    && curl -fsSL -o /tmp/deno.zip \
        "https://github.com/denoland/deno/releases/download/v${DENO_VERSION}/deno-${deno_arch}.zip" \
    && unzip -d /usr/local/bin /tmp/deno.zip \
    && rm /tmp/deno.zip \
    && deno --version

WORKDIR /app

COPY requirements.txt ./
RUN pip install --upgrade pip \
    && pip install -r requirements.txt
RUN pip install --no-cache-dir -U yt-dlp curl_cffi ytmusicapi

RUN useradd --create-home --uid 1000 botuser

COPY --chown=botuser:botuser . .

RUN mkdir -p /app/data \
    && chown -R botuser:botuser /app

USER botuser

EXPOSE 10000

CMD ["python", "-m", "bot.main"]
