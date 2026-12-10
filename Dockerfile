FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8081 \
    KUNST_ROOT=/data/kunst \
    STATE_DIR=/data/state

RUN apk add --no-cache \
    vips-tools \
    jpeg-dev \
    zlib-dev \
    tiff-dev \
    libwebp-dev \
    && pip install --no-cache-dir pillow

WORKDIR /app

COPY server/ ./server/
COPY public/ ./public/
COPY config/ ./config/

EXPOSE 8081

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python3 -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8081\")}/api/health', timeout=2)"

CMD ["python3", "/app/server/app.py"]
