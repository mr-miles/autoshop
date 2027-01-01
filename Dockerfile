# Plain container for the add-on service. Home Assistant add-on packaging comes later.
FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn openpyxl
COPY addon/autoshop /app/autoshop
ENV AUTOSHOP_DB=/data/autoshop.db
VOLUME /data
EXPOSE 8100
CMD ["python", "-m", "autoshop"]
