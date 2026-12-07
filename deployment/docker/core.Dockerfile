FROM python:3.12-slim

# tesseract-ocr provides the OCR binary pytesseract shells out to; libpam + the
# passwd tools are what the box-user auth (login + first-run create-user) uses.
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        libpam0g \
        passwd \
        network-manager \
        wireless-tools \
        wpasupplicant \
        iw \
        iproute2 \
        hostapd \
        dnsmasq-base \
        util-linux \
        procps \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm -f /tmp/requirements.txt

WORKDIR /app
CMD ["python", "server.py"]
