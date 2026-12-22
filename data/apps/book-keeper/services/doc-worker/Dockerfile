FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-deu \
    tesseract-ocr-eng \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY services/doc-worker/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY book_keeper /app/book_keeper
COPY db /app/db
COPY services/doc-worker/worker.py /app/worker.py

RUN useradd -m -u 10003 docworker && chown -R docworker:docworker /app
USER docworker

ENV PYTHONUNBUFFERED=1 BOOKKEEPER_OFFLINE_ONLY=1
CMD ["python", "/app/worker.py"]
