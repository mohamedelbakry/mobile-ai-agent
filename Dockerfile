FROM python:3.12-slim

# Unbuffered logs, and keep everything the agent writes in one volume.
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data

# A few tools the agent can actually use from its shell tool.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git jq ripgrep \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

# Run as a normal user, not root.
RUN useradd --create-home --uid 1000 agent \
    && mkdir -p /data/workspace \
    && chown -R agent:agent /data /app
USER agent

VOLUME ["/data"]

# Only used by hosts that expect an open port (Hugging Face Spaces, Render).
EXPOSE 8080

CMD ["python", "-m", "app"]
