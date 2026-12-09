"""InfraPulse demo service.

A small FastAPI app whose job is to be *observed*: it exposes health and
Prometheus metrics, writes structured JSON logs, and has endpoints that are
deliberately slow or flaky so dashboards and alerts have something to show.
"""

import asyncio
import json
import logging
import os
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Histogram,
    disable_created_metrics,
    generate_latest,
)

# ---------------------------------------------------------------------------
# Structured JSON logging
# ---------------------------------------------------------------------------


class JsonFormatter(logging.Formatter):
    """Render each log record as a single-line JSON object.

    One JSON object per line ("JSON lines") is what log shippers such as
    Loki, Fluent Bit or CloudWatch expect, and it is trivially greppable
    with `jq`.
    """

    # Extra fields we attach to request logs via `logger.info(..., extra=...)`.
    EXTRA_FIELDS = ("method", "path", "status", "latency_ms")

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        for field in self.EXTRA_FIELDS:
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        return json.dumps(entry)


def setup_logging() -> logging.Logger:
    """Log to stdout (for `docker logs`) and to a file (for log rotation/shipping)."""
    log_file = Path(os.getenv("LOG_FILE", "./logs/app.log"))
    log_file.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("infrapulse")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()  # avoid duplicate handlers if the module is reloaded
    logger.propagate = False  # don't double-print via the root logger

    formatter = JsonFormatter()
    for handler in (logging.StreamHandler(sys.stdout), logging.FileHandler(log_file)):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


logger = setup_logging()

# ---------------------------------------------------------------------------
# Prometheus metrics
# ---------------------------------------------------------------------------
# Labels are kept low-cardinality on purpose: `endpoint` is the route
# *template* (e.g. /api/items), never the raw URL, so a scanner hitting
# thousands of random paths cannot create thousands of time series.

# Skip the extra `*_created` timestamp series prometheus_client adds per label
# set; Prometheus doesn't need them and they double the series count.
disable_created_metrics()

REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total HTTP requests handled",
    ["method", "endpoint", "status_code"],
)
REQUEST_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "endpoint", "status_code"],
    # Buckets chosen around the 0.1s-1.5s range that /api/slow produces.
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.5, 5.0),
)
ERROR_COUNT = Counter(
    "http_errors_total",
    "Total HTTP responses with a 5xx status",
    ["method", "endpoint", "status_code"],
)

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

START_TIME = time.monotonic()  # monotonic: unaffected by system clock changes
ERROR_RATE = 0.3

app = FastAPI(title="InfraPulse", version="0.1.0")


def endpoint_label(request: Request) -> str:
    """Return the matched route template, or a fixed label for unknown paths."""
    route = request.scope.get("route")
    return getattr(route, "path", "unmatched")


@app.middleware("http")
async def observe_requests(request: Request, call_next):
    """Measure and log every request, so new routes are covered automatically."""
    start = time.perf_counter()
    status = 500  # assume failure until a response is actually produced
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        # `finally` runs even if the handler raised, so crashes are still counted.
        elapsed = time.perf_counter() - start
        labels = (request.method, endpoint_label(request), str(status))
        REQUEST_COUNT.labels(*labels).inc()
        REQUEST_LATENCY.labels(*labels).observe(elapsed)
        if status >= 500:
            ERROR_COUNT.labels(*labels).inc()
        logger.info(
            "request handled",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": status,
                "latency_ms": round(elapsed * 1000, 2),
            },
        )


@app.get("/health")
def health() -> dict:
    """Liveness check used by Docker HEALTHCHECK and later by monitoring scripts."""
    return {"status": "ok", "uptime_seconds": round(time.monotonic() - START_TIME, 2)}


@app.get("/metrics")
def metrics() -> Response:
    """Expose all metrics in the Prometheus text format for scraping."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


ITEMS = [
    {"id": 1, "name": "web-01", "role": "frontend"},
    {"id": 2, "name": "db-01", "role": "database"},
    {"id": 3, "name": "cache-01", "role": "cache"},
]


@app.get("/api/items")
def list_items() -> dict:
    """Return a small fake inventory list."""
    return {"items": ITEMS, "count": len(ITEMS)}


@app.get("/api/slow")
async def slow() -> dict:
    """Sleep 0.1-1.5s so the latency histogram has an interesting spread."""
    delay = random.uniform(0.1, 1.5)
    await asyncio.sleep(delay)  # async sleep: doesn't block other requests
    return {"delay_seconds": round(delay, 3)}


@app.get("/api/error")
def flaky() -> dict:
    """Fail with HTTP 500 roughly 30% of the time, to demo error alerts."""
    if random.random() < ERROR_RATE:
        raise HTTPException(status_code=500, detail="simulated failure")
    return {"status": "ok"}
