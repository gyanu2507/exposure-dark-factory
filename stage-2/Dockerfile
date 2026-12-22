FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PORT=8080 EXPOSURE_DB=/data/exposure.sqlite3
WORKDIR /service
RUN mkdir -p /data && chown nobody:nogroup /data
COPY common.py domain.py server.py storage.py versions.py dashboard.html ./
USER nobody
EXPOSE 8080
CMD ["python3", "-B", "server.py"]
