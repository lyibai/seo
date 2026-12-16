FROM python:3.12-slim

WORKDIR /app
COPY backend /app/backend
ENV SEO_DB=/data/analytics.db \
    PYTHONUNBUFFERED=1 \
    SEO_QUIET=1

RUN useradd --system --uid 10001 --home-dir /app appuser \
    && mkdir -p /data && chown -R appuser:appuser /data /app
USER appuser

VOLUME ["/data"]
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/health', timeout=3)"

CMD ["python3", "backend/app.py", "serve", "--host", "0.0.0.0", "--port", "8787", "--db", "/data/analytics.db"]
