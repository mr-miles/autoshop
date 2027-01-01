# Home Assistant add-on image. The build context is this folder (addon/).
# The base tag is unverified; check it against https://github.com/home-assistant/docker-base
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
