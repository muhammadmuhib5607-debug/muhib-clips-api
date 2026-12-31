# PO-token provider (helps YouTube accept requests from a cloud server)
FROM brainicism/bgutil-ytdlp-pot-provider:2.0.2 AS pot

FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-pip ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt
COPY --from=pot /app /opt/pot
COPY app.py start.sh ./
RUN chmod +x start.sh
ENV PORT=10000
EXPOSE 10000
CMD ["./start.sh"]
