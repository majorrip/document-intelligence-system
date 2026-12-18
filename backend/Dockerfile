# Ubuntu 24.04 ships Python 3.12 and Tesseract 5.3 from the same archive.
FROM ubuntu:24.04

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 DEBIAN_FRONTEND=noninteractive \
    VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv tesseract-ocr tesseract-ocr-eng \
        libgl1 libglib2.0-0 ca-certificates && rm -rf /var/lib/apt/lists/* && python3 -m venv /opt/venv
WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
RUN pip install -r requirements-dev.txt
# Pre-fetch the local embedding model so containers start offline (best effort). It goes in a fixed
# folder that the non-root app user owns (fastembed's default, /tmp/fastembed_cache, ends up owned by root).
ENV FASTEMBED_CACHE_PATH=/opt/fastembed
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')" || echo "embedding model not downloaded; hashed embeddings will be used"
COPY . .
RUN useradd --create-home --uid 10001 app && mkdir -p /data /opt/fastembed && chown -R app /data /app /opt/fastembed
USER app
ENV DATA_DIR=/data
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers"]
