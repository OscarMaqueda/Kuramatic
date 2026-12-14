# Kuramatic: self-hosted vault for Minecraft schematics
# Stage 1: install the Python dependencies into a virtualenv
FROM python:3.13-alpine AS deps
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt /tmp/
RUN pip install --only-binary=:all: -r /tmp/requirements.txt \
 && find /opt/venv -name '__pycache__' -prune -exec rm -rf {} + \
 && find /opt/venv -name 'tests' -path '*site-packages/numpy*' -prune -exec rm -rf {} +

# Stage 2: the app, without build tools
FROM python:3.13-alpine
LABEL org.opencontainers.image.title="Kuramatic" \
      org.opencontainers.image.description="Self-hosted vault for Minecraft schematics (.litematic, .schem, .schematic, .nbt)"
# su-exec: the entrypoint drops from root to the user that owns /data (see entrypoint.sh)
RUN apk add --no-cache su-exec && mkdir -p /data
COPY --from=deps /opt/venv /opt/venv
COPY kuramatic /app/kuramatic
COPY --chmod=755 entrypoint.sh /usr/local/bin/kuramatic-entrypoint
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    KURAMATIC_DATA_DIR=/data HOST=0.0.0.0 PORT=8000
WORKDIR /app
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"
ENTRYPOINT ["kuramatic-entrypoint"]
CMD ["python", "-m", "kuramatic"]
