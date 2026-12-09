FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AVERA_HOST=0.0.0.0 \
    AVERA_PORT=8780 \
    AVERA_DATA_DIR=/data \
    AVERA_DB_DIR=/data/db \
    AVERA_ASSETS_DIR=/data/assets

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg ca-certificates && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml VERSION /app/
COPY server /app/server
COPY packages /app/packages
COPY apps/web /app/apps/web

RUN pip install --no-cache-dir .

VOLUME ["/data/db", "/data/assets"]
EXPOSE 8780

CMD ["uvicorn", "server.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8780"]
