FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    AVERA_HOST=0.0.0.0 \
    AVERA_PORT=8780 \
    AVERA_DISCOVERY_ENABLED=1 \
    AVERA_DISCOVERY_UDP_PORT=8781 \
    AVERA_DATA_DIR=/data \
    AVERA_DB_DIR=/data/db \
    AVERA_ASSETS_DIR=/data/assets \
    AVERA_PLUGINS_DIR=/plugins

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg ca-certificates tzdata && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml VERSION AGENTS.md /app/
COPY server /app/server
COPY packages /app/packages
COPY apps/web /app/apps/web
COPY apps/userscript /app/apps/userscript
COPY plugins-examples /app/plugins-examples

RUN pip install --no-cache-dir ".[vision]"

VOLUME ["/data/db", "/data/assets", "/plugins"]
EXPOSE 8780 8781/udp

CMD ["uvicorn", "server.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8780"]
