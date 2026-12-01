# ==============================================================================
# Allied Operations backend: FastAPI on Uvicorn, Python 3.11
#
#   docker compose up --build          (with the frontend; see docker-compose.yml)
#
# One process, one worker: the app runs its own background workers (mailbox,
# monday inbox, coordination and autopilot) inside the web process, so a second
# Uvicorn worker would run every automation twice.
# ==============================================================================

# --- Build: install dependencies into a virtualenv ---------------------------
FROM python:3.11-slim-bookworm AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt /tmp/requirements.txt
COPY requirements-docling.txt /tmp/requirements-docling.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r /tmp/requirements.txt
# Optional document reader (Docling, MIT). Off unless built with WITH_DOCLING=1. It adds about 2 GB (PyTorch, CPU build) and its models are fetched HERE, at build time, so the running app never
# downloads anything. The warm-up reads one tiny picture so every model file is in place before the image is sealed.
ARG WITH_DOCLING=0
ENV HF_HOME=/opt/hf-cache
RUN mkdir -p /opt/hf-cache
RUN if [ "$WITH_DOCLING" = "1" ]; then \
      /opt/venv/bin/pip install -r /tmp/requirements-docling.txt \
      \
      && /opt/venv/bin/python -c "from PIL import Image, ImageDraw; im=Image.new('RGB',(600,200),'white'); ImageDraw.Draw(im).text((20,20),'Qty 2 Price 10.00',fill='black'); im.save('/tmp/w.png'); from docling.document_converter import DocumentConverter; DocumentConverter().convert('/tmp/w.png')" ; \
    fi

# --- Runtime ------------------------------------------------------------------
FROM python:3.11-slim-bookworm AS runtime

# tesseract-ocr (+ eng, osd and Simplified Chinese data): pytesseract reads scanned POs, vendor quotes and drawings through it, Chinese pages included.
# tini: passes stop signals on, so the workers shut down cleanly.
# fonts-dejavu-core: PDF downloads need a font with Vietnamese accents (Chinese uses reportlab's built-in font).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-osd tesseract-ocr-chi-sim tini fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Fixed uid/gid, so host folders mounted at /app/data and /app/output can be
# made writable with: chown -R 10001:10001 data output
RUN groupadd -r -g 10001 allied && useradd -r -u 10001 -g allied -d /app allied

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    # The master catalog (items, customers, vendors, aliases) is rewritten by
    # CSV imports, so it lives in the data volume, not in the image. The
    # entrypoint copies the shipped defaults in only where a file is missing.
    DATA_DIR=/app/data/catalog \
    MASTER_ITEMS_PATH=/app/data/catalog/master_items.csv \
    MASTER_CUSTOMERS_PATH=/app/data/catalog/master_customers.csv \
    MASTER_VENDORS_PATH=/app/data/catalog/master_vendors.csv \
    ALIAS_DICT_PATH=/app/data/catalog/alias_dictionary.json

WORKDIR /app
COPY --from=build /opt/venv /opt/venv
# Docling's model files (empty unless built with WITH_DOCLING=1); the running app reads them offline and never downloads.
COPY --from=build /opt/hf-cache /opt/hf-cache
ENV HF_HOME=/opt/hf-cache HF_HUB_OFFLINE=1
COPY --chown=allied:allied app/ ./app/
COPY --chown=allied:allied migrations/ ./migrations/
COPY --chown=allied:allied alembic.ini ./alembic.ini
COPY --chmod=755 docker/backend-entrypoint.sh /usr/local/bin/backend-entrypoint
RUN mkdir -p /app/data /app/output && chown -R allied:allied /app/data /app/output

USER allied
EXPOSE 8000
VOLUME ["/app/data", "/app/output"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live', timeout=4)"]

ENTRYPOINT ["tini", "--", "backend-entrypoint"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "20"]
