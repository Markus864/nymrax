FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 NYMRAX_HOME=/data \
    NYMRAX_HOST=0.0.0.0 NYMRAX_PORT=9101

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libportaudio2 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src ./src
COPY vault-template ./vault-template
ARG EXTRAS=slack,google,social,mcp
RUN pip install --no-cache-dir ".[${EXTRAS}]"

RUN useradd --create-home --uid 1000 nymrax && mkdir -p /data && chown nymrax /data
USER nymrax
VOLUME ["/data"]
EXPOSE 9101
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:9101/health').status==200 else 1)"
CMD ["nymrax", "serve"]
