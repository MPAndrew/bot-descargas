FROM python:3.12-alpine

LABEL org.opencontainers.image.title="bot-descargas" \
      org.opencontainers.image.description="Bot de Telegram: envía enlaces, magnets o archivos y los descarga en tu NAS"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ruta=/home/descargas \
    ruta_archivos=/home/archivos

RUN apk add --no-cache ffmpeg \
 && pip install "python-telegram-bot==21.*" requests beautifulsoup4 "yt-dlp[default]" \
 && mkdir -p /home/descargas /home/archivos

WORKDIR /app
COPY bot.py .

VOLUME ["/home/descargas", "/home/archivos"]

CMD ["python", "/app/bot.py"]
