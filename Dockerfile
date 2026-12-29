FROM python:3.13-slim
WORKDIR /app
COPY app.py /app/app.py
COPY publishing.py /app/publishing.py
COPY static /app/static
ENV HOST=0.0.0.0 PORT=8080 DATA_DIR=/data PHOTOS_DIR=/photos TZ=America/Toronto MAX_REQUEST_BYTES=33554432 PYTHONUNBUFFERED=1
RUN DEBIAN_FRONTEND=noninteractive apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/* && mkdir -p /data /photos && chown -R 10001:10001 /data /photos
USER 10001:10001
EXPOSE 8080
CMD ["python", "/app/app.py"]
