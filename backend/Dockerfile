FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# CPU-only PyTorch wheel keeps the image small and reproducible
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.2"
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY aegis ./aegis
COPY tests ./tests
COPY run_dev.py .

RUN useradd --create-home --uid 10001 aegis  && mkdir -p /app/.hypothesis && chown aegis:aegis /app/.hypothesis
USER aegis
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --retries=10 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health').status==200 else 1)"

# One API worker: simulation sessions are stateful in-process objects.
CMD ["uvicorn", "aegis.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
