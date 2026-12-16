FROM python:3.12-slim
WORKDIR /opt/castor
COPY requirements.lock .
RUN grep -E '^(annotated-doc|annotated-types|anyio|certifi|charset-normalizer|click|fastapi|h11|idna|opentelemetry-api|psycopg|psycopg-binary|pyarrow|pydantic|pydantic_core|python-dotenv|redis|requests|starlette|typing-inspection|typing_extensions|tzdata|urllib3|uvicorn)==' requirements.lock > web.lock \
    && python -m pip install --no-cache-dir --only-binary=:all: -r web.lock
CMD ["python", "-B", "-m", "uvicorn", "backend.app.api.reader:app", "--host", "0.0.0.0", "--port", "8765", "--no-access-log", "--timeout-graceful-shutdown", "3"]
