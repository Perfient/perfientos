FROM python:3.12-slim

WORKDIR /app
COPY services/api/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY book_keeper /app/book_keeper
COPY db /app/db
COPY services/api/main.py /app/main.py

RUN useradd -m -u 10001 bookkeeper && chown -R bookkeeper:bookkeeper /app
USER bookkeeper

ENV PYTHONUNBUFFERED=1 BOOKKEEPER_OFFLINE_ONLY=1
EXPOSE 8088
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8088"]
