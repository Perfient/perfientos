FROM python:3.12-slim

WORKDIR /app

COPY backend/ requirements.txt* ./
RUN if [ -f requirements.txt ]; then pip install --no-cache-dir -r requirements.txt; fi

COPY . /app

EXPOSE 8080

CMD ["uvicorn", "backend.router:router", "--host", "0.0.0.0", "--port", "8080"]
