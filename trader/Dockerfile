# --- builder stage ---
FROM python:3.14-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Install uv (fast Python package manager)
RUN pip install --no-cache-dir uv

# Copy dependency manifests first for layer caching
COPY pyproject.toml uv.lock ./

# Install all deps (project + dev) into the project venv
RUN uv sync --frozen --no-install-project --extra dev

# Copy source and install the project itself
COPY src ./src
COPY config ./config
COPY README.md ./
RUN uv sync --frozen

# --- runtime stage ---
FROM python:3.14-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app

WORKDIR /app

# Non-root user for safety
RUN groupadd -r trader && useradd -r -g trader -d /app trader

# Copy the prepared venv and project from builder
COPY --from=builder --chown=trader:trader /app/.venv /app/.venv
COPY --from=builder --chown=trader:trader /app/src /app/src
COPY --from=builder --chown=trader:trader /app/config /app/config
COPY --from=builder --chown=trader:trader /app/README.md /app/README.md

# Persistent state directories
RUN mkdir -p /app/data /app/logs && chown -R trader:trader /app/data /app/logs
VOLUME ["/app/data", "/app/logs"]

USER trader

# Dashboard port (configurable via DASHBOARD_PORT env var at runtime)
EXPOSE 8080

# Default: paper mode. Override with: docker run -e LIVE_TRADING=1 ...
CMD ["python", "-m", "src.main"]