FROM python:3.12-slim

WORKDIR /app
ENV CG_DB=/data/context.db \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml ./
COPY api.py server.py seed.py ./
COPY cg/ ./cg/
RUN pip install --no-cache-dir .
RUN mkdir -p /data
VOLUME ["/data"]
EXPOSE 8000

CMD ["pgraph", "serve", "--host", "0.0.0.0"]
