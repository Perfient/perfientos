FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
ENV GAIA_HOME=/gaia-data

RUN apt-get update && apt-get install -y --no-install-recommends git curl libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Install upstream AMD GAIA (MIT License, https://github.com/amd/gaia).
# Note: GAIA is an optional user-installed runtime and is NOT part of PerfientOS.
# Pin GAIA_REF to a specific release tag (e.g., --build-arg GAIA_REF=v0.2.0) in production
# and audit installed transitive Python dependencies before redistribution.
ARG GAIA_REF=main
RUN git clone --depth 1 --branch ${GAIA_REF} https://github.com/amd/gaia.git /tmp/gaia \
    && pip install --no-cache-dir "/tmp/gaia[api,browser,rag]" \
    && pip install --no-cache-dir "/tmp/gaia/hub/agents/gaia/python" \
    && if [ -d "/tmp/gaia/hub/agents/chat/python" ]; then pip install --no-cache-dir "/tmp/gaia/hub/agents/chat/python"; fi \
    && rm -rf /tmp/gaia \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* \
    && python -c "import fastapi, uvicorn, httpx, gaia.api.openai_server, gaia_agent; print('GAIA stack OK')"

COPY gaia-entrypoint.sh /usr/local/bin/gaia-entrypoint.sh
COPY gaia_server.py /usr/local/bin/gaia_server.py
RUN chmod +x /usr/local/bin/gaia-entrypoint.sh

EXPOSE 8080

CMD ["/usr/local/bin/gaia-entrypoint.sh"]
