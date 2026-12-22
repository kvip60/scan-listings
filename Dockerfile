FROM python:3.13-slim
WORKDIR /app
COPY app.py /app/app.py
COPY static /app/static
ENV HOST=0.0.0.0 PORT=8080 DATA_DIR=/data PYTHONUNBUFFERED=1
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8080
CMD ["python", "/app/app.py"]
