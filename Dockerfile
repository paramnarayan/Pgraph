FROM python:3.12-slim

WORKDIR /app
ENV CG_DB=/data/context.db \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml ./
COPY cg/*.py ./cg/
RUN pip install --no-cache-dir .

COPY api.py server.py seed.py ./
COPY tests/data/retrieval.json ./tests/data/retrieval.json
COPY static/index.html static/cytoscape.min.js static/cytoscape.LICENSE ./static/
RUN mkdir -p /data
VOLUME ["/data"]
EXPOSE 8000

CMD ["sh", "-c", "python seed.py && exec python -m uvicorn api:app --host 0.0.0.0 --port 8000"]
