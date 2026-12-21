# syntax=docker/dockerfile:1

# Stage 1: Build Vue 3 frontend with runtime BASE_PATH placeholder
FROM node:20-alpine AS frontend-builder
ARG NPM_REGISTRY=
WORKDIR /build/frontend
COPY frontend/package.json ./
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: Minimal Python 3.11 runtime (non-root UID/GID 10001)
FROM python:3.11-slim AS runtime
ARG PIP_INDEX_URL=
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOST=0.0.0.0 \
    PORT=8092 \
    COWRITE_AUTH_MODE=password \
    DATA_DIR=/data \
    FRONTEND_DIST_DIR=/app/frontend/dist \
    COWRITE_MIGRATIONS_DIR=/app/backend/migrations

WORKDIR /app/backend

COPY backend/pyproject.toml ./
COPY backend/app ./app
COPY backend/migrations /app/backend/migrations
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

RUN (if [ -n "$PIP_INDEX_URL" ]; then pip install --no-cache-dir -i "$PIP_INDEX_URL" .; else pip install --no-cache-dir .; fi) \
    && groupadd -g 10001 cowrite \
    && useradd -u 10001 -g 10001 -M -s /usr/sbin/nologin cowrite \
    && mkdir -p /data \
    && chown -R 10001:10001 /data /app

USER 10001:10001
VOLUME ["/data"]
EXPOSE 8092

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8092/api/healthz', timeout=3).read()" || exit 1

CMD ["cowrite-server"]
