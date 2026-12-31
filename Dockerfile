# hugmesh-discord-bridge: a Discord bot that relays one Discord channel to one Matrix room.
FROM python:3.13-alpine
ARG VERSION=dev
LABEL org.opencontainers.image.title="hugmesh-discord-bridge" \
      org.opencontainers.image.description="Discord channel to Matrix room bridge bot" \
      org.opencontainers.image.source="https://github.com/hugmesh/hugmesh-discord-bridge" \
      org.opencontainers.image.licenses="Apache-2.0"
# /data holds the links and message ids. It must exist and belong to the bridge here: a new Docker volume
# mounted on it takes over its owner, and a root-owned one stops the bridge at start.
RUN adduser -D -u 10001 bridge && install -d -o bridge -g bridge /data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src/ /app/src/
ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=3)"
ENTRYPOINT ["python", "-m", "hugmesh_discord_bridge"]
