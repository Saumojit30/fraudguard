FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    FRAUDGUARD_DB_PATH=/data/fraudguard.db \
    FRAUDGUARD_BUNDLE_DIR=/app/artifacts/bundle \
    FRAUDGUARD_POLICY_PATH=/app/artifacts/policy.json

WORKDIR /app
COPY requirements-prod.txt .
RUN pip install --no-cache-dir -r requirements-prod.txt

COPY src/ src/
# Bundle + policy are copied when present in the build context
# (artifacts/bundle/, artifacts/policy.json); the image also
# builds without them and then reports readiness 503 honestly.
# Checksums are verified at startup either way.
COPY artifacts/ artifacts/

RUN useradd --create-home app && mkdir -p /data \
    && chown -R app:app /app /data
USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=4).status==200 else 1)"

# 1 worker measured best (Change 6: 2 workers worse under
# SQLite write contention on shared CPUs).
CMD ["uvicorn", "fraudguard.api.app:make_app", "--factory", \
     "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
