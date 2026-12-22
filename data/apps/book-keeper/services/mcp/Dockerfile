FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir pydantic>=2.10.0 cryptography>=44.0.0 httpx>=0.27.0 pypdf>=5.0.0 lxml>=5.0.0

COPY book_keeper /app/book_keeper
COPY db /app/db
COPY services/mcp/server.py /app/server.py

RUN useradd -m -u 10004 mcpuser && chown -R mcpuser:mcpuser /app
USER mcpuser

ENV PYTHONUNBUFFERED=1 BOOKKEEPER_OFFLINE_ONLY=1 MCP_PORT=8765
EXPOSE 8765
CMD ["python", "/app/server.py"]
