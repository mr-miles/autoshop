# Home Assistant add-on image. The build context is this folder (addon/).
# Base tag confirmed to exist on ghcr.io on 2027-01-01. Newer: 3.13-alpine3.24, 3.14-alpine3.24
# (not tried: the dependencies' wheels on them are unchecked).
ARG BUILD_FROM=ghcr.io/home-assistant/aarch64-base-python:3.13-alpine3.22
FROM ${BUILD_FROM}

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY autoshop /app/autoshop
COPY run.sh /run.sh
RUN chmod a+x /run.sh
ENV PYTHONPATH=/app
CMD ["/run.sh"]
