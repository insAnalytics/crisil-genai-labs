# Container image for the capabilities API (Module 8). Built with uv from the same lock file as your laptop.
#
# Build and run from the repository folder (crisil-genai-labs):
#   docker build -f m8_platform/deploy/Dockerfile -t crisil-genai-api:1.0.0 .
#   docker run -p 8000:8000 --env-file .env crisil-genai-api:1.0.0
# Or with Docker Compose:  docker compose up --build   (API only; profiles add Jaeger and Neo4j, see docker-compose.yml)
# No Docker? Run the same API with uvicorn, or deploy the code to App Service: see DEPLOY.md.
# Not built on the machine that prepared the course (no Docker there). The CI pipelines (azure-pipelines.yml,
# .github/workflows/ci.yml) include a build step; build it once yourself before relying on it in class.
#
# Good practice shown here:
#   - dependencies from uv.lock (--locked): the image has exactly the versions you tested
#   - dependency layer before code layer: changing code does not reinstall packages
#   - no secrets in the image: .env is excluded (.dockerignore) and passed at run time
#   - runs as a non-root user, with a health check

FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:0.10 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    LLM_LOG=off \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app

# 1. Dependencies only (cached until pyproject.toml or uv.lock change). Only the core set: the dev, extras and
#    tools groups (pytest, Key Vault SDK, LlamaIndex, RAGAS, NeMo ...) are left out, which keeps the image small.
COPY pyproject.toml uv.lock .python-version README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-install-project --no-dev --no-default-groups

# 2. The code and the (fictional) data the API serves
COPY common ./common
COPY m1_architecture ./m1_architecture
COPY m2_models ./m2_models
COPY m3_rag ./m3_rag
COPY m6_security ./m6_security
COPY m8_platform ./m8_platform
COPY data ./data

RUN useradd --create-home --uid 1000 app && mkdir -p runs indexes && chown -R app /app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["uvicorn", "m8_platform.service.app:app", "--host", "0.0.0.0", "--port", "8000"]
