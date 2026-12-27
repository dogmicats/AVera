# Stage 1: Build official React 19 + Vite 7 web frontend (static bundle only)
FROM node:22-alpine AS web-builder

WORKDIR /src/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci

COPY packages/design-tokens /src/packages/design-tokens
COPY apps/web /src/apps/web
RUN npm run build

# Select the same import graph, offline tables, browser licenses and model
# attribution as the portable app. Do not copy the build tree into the final image.
FROM python:3.12-slim AS public-inputs
WORKDIR /src
COPY tools/release_files.py tools/check_secrets.py /src/tools/
COPY VERSION LICENSE /src/
COPY publishing/licenses/YuNet-MIT.txt /src/publishing/licenses/
COPY deploy/licenses/tokenizers-Apache-2.0.txt /src/deploy/licenses/
COPY server /src/server
COPY plugins-examples /src/plugins-examples
COPY apps/legacy-dev /src/apps/legacy-dev
COPY apps/userscript/avera-companion.user.js /src/apps/userscript/
COPY --from=web-builder /src/packages/design-tokens /src/packages/design-tokens
COPY --from=web-builder /src/apps/web /src/apps/web
RUN python -B tools/release_files.py stage /public --docker-compat

# Lightweight Python runtime image (no Node/node_modules in final image)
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

COPY pyproject.toml README.md /app/
COPY --from=public-inputs /public/ /app/

RUN pip install --no-cache-dir ".[vision]" && \
    pip list --disable-pip-version-check --format=json > /app/notices/python-packages.json && \
    dpkg-query -W > /app/notices/system-packages.txt && \
    ffmpeg -version > /app/notices/ffmpeg-build.txt

VOLUME ["/data/db", "/data/assets", "/plugins"]
EXPOSE 8780 8781/udp

CMD ["uvicorn", "server.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8780"]
