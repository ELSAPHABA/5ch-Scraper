FROM python:3.11-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY docker-entrypoint.sh ./
RUN pip install --no-cache-dir ".[postgres]" && scrapling install && chmod +x docker-entrypoint.sh

ENTRYPOINT ["./docker-entrypoint.sh"]
