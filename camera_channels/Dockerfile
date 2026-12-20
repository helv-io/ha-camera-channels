FROM alpine:3.25

RUN apk add --no-cache \
      ca-certificates \
      ffmpeg \
      python3 \
      tzdata

WORKDIR /app
COPY server.py index.html /app/
RUN chmod +x /app/server.py

CMD ["python3", "-u", "/app/server.py"]
