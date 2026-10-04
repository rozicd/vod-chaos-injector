FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.3 /uv /uvx /bin/

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-install-project --no-dev

COPY src ./src
COPY scenarios ./scenarios
RUN uv sync --locked --no-dev

ENV PATH="/app/.venv/bin:${PATH}"

# 8000: HTTP API, 9464: Prometheus scrape endpoint (OTel metrics)
EXPOSE 8000 9464

CMD ["uvicorn", "chaos_injector.main:app", "--host", "0.0.0.0", "--port", "8000"]
