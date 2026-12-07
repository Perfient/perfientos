FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        nodejs npm git make \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
USER 65534:65534
CMD ["sleep", "infinity"]
