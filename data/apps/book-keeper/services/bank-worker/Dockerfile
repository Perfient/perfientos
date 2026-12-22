FROM python:3.12-slim

WORKDIR /app
COPY services/bank-worker/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY book_keeper /app/book_keeper
COPY db /app/db
COPY services/bank-worker/worker.py /app/worker.py

RUN useradd -m -u 10002 bankworker && chown -R bankworker:bankworker /app
USER bankworker

ENV PYTHONUNBUFFERED=1 BOOKKEEPER_OFFLINE_ONLY=1
CMD ["python", "/app/worker.py"]
