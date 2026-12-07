FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY deployment/gateway/web_research_gateway.py /app/web_research_gateway.py
EXPOSE 8090
CMD ["python", "/app/web_research_gateway.py"]
