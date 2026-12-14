FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8081 \
    KUNST_ROOT=/data/kunst \
    STATE_DIR=/data/state

RUN apt-get update && apt-get install -y --no-install-recommends \
    libvips-tools \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir pillow pillow-heif numpy opencv-python-headless fastembed

ENV HOME=/data/state \
    HF_HOME=/data/state/models/hf \
    XDG_CACHE_HOME=/data/state/models/cache

WORKDIR /app

COPY server/ ./server/
COPY public/ ./public/
COPY config/ ./config/

EXPOSE 8081

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python3 -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8081\")}/api/health', timeout=2)"

CMD ["python3", "/app/server/app.py"]
