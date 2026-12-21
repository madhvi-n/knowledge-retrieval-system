FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
WORKDIR /app
# The base image is pinned by digest (Dependabot proposes new ones); the upgrade below still takes the distribution's
# security fixes released since, which CI scans for.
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
# What Hugging Face served must be the exact model we tested with (revision and file checksums in models.lock.json).
COPY models.lock.json scripts/verify_model.py /tmp/model-check/
RUN python /tmp/model-check/verify_model.py "${EMBED_MODEL}" && rm -rf /tmp/model-check
ENV HF_HUB_OFFLINE=1
COPY alembic.ini .
COPY api api
COPY core core
COPY rag rag
COPY db db
COPY worker worker
# /data holds uploaded files and the local search index; compose mounts one volume there for api and worker.
RUN useradd --system app && mkdir -p /data/files /data/index && chown -R app /data
# The release version (deploy-vm.yml passes it from the tag), reported by telemetry as service.version. Last, so a new
# version does not rebuild the layers above.
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}
USER app
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
