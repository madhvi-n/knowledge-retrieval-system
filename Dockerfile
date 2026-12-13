FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir --retries 10 --timeout 120 --require-hashes -r requirements.txt
# The local embedding model is baked into the image so nothing is downloaded at run time (Azure, or offline).
# Build with --build-arg EMBED_MODEL=BAAI/bge-base-en-v1.5 to ship a different one.
ARG EMBED_MODEL=BAAI/bge-small-en-v1.5
ENV FASTEMBED_CACHE_PATH=/opt/models
# Hugging Face answers 429 to busy shared build machines, so try a few times before giving up.
RUN ok=0; for i in 1 2 3 4 5; do \
      if python -c "from fastembed import TextEmbedding; TextEmbedding('${EMBED_MODEL}')"; then ok=1; break; fi; \
      sleep $((i * 15)); \
    done; [ "$ok" = 1 ] && chmod -R a+rX /opt/models
ENV HF_HUB_OFFLINE=1
COPY alembic.ini .
COPY api api
COPY core core
COPY rag rag
COPY db db
COPY worker worker
# /data holds uploaded files and the local search index; compose mounts one volume there for api and worker.
RUN useradd --system app && mkdir -p /data/files /data/index && chown -R app /data
USER app
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
