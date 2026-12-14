# Stage 1: Build official React 19 + Vite 7 web frontend (static bundle only)
FROM node:22-alpine AS web-builder

WORKDIR /src/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci

COPY packages/design-tokens /src/packages/design-tokens
COPY apps/web /src/apps/web
RUN npm run build

# Stage 2: Lightweight Python runtime image (no Node/node_modules in final image)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    AVERA_DEPLOYMENT=docker \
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
COPY apps/web/index.html /app/apps/web/index.html
COPY --from=web-builder /src/apps/web/dist /app/apps/web/dist
COPY apps/legacy-dev /app/apps/legacy-dev
COPY apps/userscript /app/apps/userscript
COPY plugins-examples /app/plugins-examples

RUN pip install --no-cache-dir ".[vision]"

VOLUME ["/data/db", "/data/assets", "/plugins"]
EXPOSE 8780 8781/udp

CMD ["uvicorn", "server.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8780"]
