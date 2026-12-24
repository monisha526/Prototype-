FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    BRIEFREADY_ENV=production \
    BRIEFREADY_DEMO_MODE=0 \
    BRIEFREADY_ENABLE_DOCS=0 \
    BRIEFREADY_DB_PATH=/data/briefready.db \
    BRIEFREADY_UPLOAD_DIR=/data/uploads

WORKDIR /app

RUN groupadd -r briefready && useradd -r -g briefready -d /app -s /sbin/nologin briefready \
    && mkdir -p /data/uploads \
    && chown -R briefready:briefready /app /data

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=briefready:briefready main.py schemas.py ./
COPY --chown=briefready:briefready routers ./routers
COPY --chown=briefready:briefready services ./services
COPY --chown=briefready:briefready scripts ./scripts
COPY --chown=briefready:briefready static ./static

USER briefready

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
