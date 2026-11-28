# Single-container image for Hugging Face Spaces (Docker SDK).
# Build context: the repository root (deploy script stages it).
# The FastAPI process serves both /api and the built React app on port 7860.

FROM node:20-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.2"
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install -r requirements.txt
COPY backend/aegis ./aegis
COPY --from=web /web/dist ./static

# Spaces run containers as UID 1000
RUN useradd --create-home --uid 1000 user && chown -R user /app
USER user

# Secrets (AEGIS_JWT_SECRET, AEGIS_API_KEYS, AEGIS_EVAL_KEY) come from Space
# settings. Free Spaces have ephemeral disks: the SQLite file resets on restart.
ENV AEGIS_STATIC_DIR=/app/static \
    AEGIS_DATABASE_URL=sqlite:////tmp/aegis.db \
    AEGIS_EXPERIMENT_WORKERS=1 \
    AEGIS_CORS_ORIGINS=""
EXPOSE 7860
CMD ["uvicorn", "aegis.main:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
