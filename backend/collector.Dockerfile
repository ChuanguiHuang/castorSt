FROM python:3.12-slim
WORKDIR /opt/castor
COPY requirements.lock .
RUN grep -E '^(certifi|charset-normalizer|idna|psycopg|psycopg-binary|python-dotenv|requests|tzdata|typing_extensions|urllib3)==' requirements.lock > collector.lock \
    && python -m pip install --no-cache-dir --only-binary=:all: -r collector.lock
CMD ["python", "-B", "-u", "-m", "scripts.collect_cls_realtime"]
