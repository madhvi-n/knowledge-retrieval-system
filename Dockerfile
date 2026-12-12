FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir --retries 10 --timeout 60 --require-hashes -r requirements.txt
# The local embedding model is baked into the image so nothing is downloaded at run time (Azure, or offline).
# Build with --build-arg EMBED_MODEL=BAAI/bge-base-en-v1.5 to ship a different one.
ARG EMBED_MODEL=BAAI/bge-small-en-v1.5
ENV FASTEMBED_CACHE_PATH=/opt/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('${EMBED_MODEL}')" && chmod -R a+rX /opt/models
ENV HF_HUB_OFFLINE=1
COPY alembic.ini .
COPY api api
COPY core core
COPY db db
COPY worker worker
# /data holds uploaded files and the local search index; compose mounts one volume there for api and worker.
RUN useradd --system app && mkdir -p /data/files /data/index && chown -R app /data
USER app
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
