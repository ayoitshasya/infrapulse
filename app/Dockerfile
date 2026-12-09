# Slim Debian base: small image, but still glibc so Python wheels install fast.
FROM python:3.13-slim

# Don't write .pyc files; flush stdout immediately so `docker logs` is live.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    LOG_FILE=/app/logs/app.log

WORKDIR /app

# Security patches: the python:3.12-slim base image lags behind Debian's security
# fixes (Trivy flagged fixed HIGH CVEs in libc, openssl and zstd). Upgrading here
# closes them. REMOVE this step once a rebuilt base image passes the Trivy scan
# in CI without it, because it makes builds slower and the image larger.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*

# Dedicated unprivileged user. A fixed UID makes volume permissions predictable.
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home app

# Copy only requirements first: this layer is cached and pip install is
# skipped on rebuilds unless the dependency list actually changes.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Now copy the source (changes often, so it goes in a later layer).
COPY main.py .
RUN mkdir -p /app/logs && chown -R app:app /app

USER app

EXPOSE 8000

# Uses Python's stdlib instead of curl, so no extra package is needed.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"

# Exec form (JSON array) so uvicorn is PID 1 and receives SIGTERM directly.
# --no-access-log: our middleware already logs each request as JSON; the
# plain-text uvicorn access log would break "one JSON object per line".
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
