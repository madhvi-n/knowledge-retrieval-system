FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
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
