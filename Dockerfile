# ---- Stage 1: frontend build ----
FROM node:22-alpine AS frontend
WORKDIR /fe
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY frontend/ ./
# the Guide page is built from these
COPY docs/USER-GUIDE.md /docs/USER-GUIDE.md
COPY docs/guide /docs/guide
RUN npm run build

# ---- Stage 2: runtime ----
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Jerusalem \
    TRANSARR_CONFIG_DIR=/config \
    TRANSARR_MEDIA_DIR=/media
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg tzdata \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/pyproject.toml ./
# packages first, on their own: a change in the app doesn't download them again
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > /tmp/packages.txt \
 && pip install -r /tmp/packages.txt
COPY backend/app ./app
COPY CHANGELOG.md ./
COPY --from=frontend /fe/dist ./app/static
VOLUME ["/config", "/media"]
EXPOSE 8787
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787", "--proxy-headers", "--no-access-log"]
