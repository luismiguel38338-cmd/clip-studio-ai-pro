FROM python:3.12-slim

# ffmpeg para editar; yt-dlp para descargar solo el pedazo pedido
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir yt-dlp

WORKDIR /app
COPY motor.py Oswald-SemiBold.ttf ./

ENV PORT=8080
EXPOSE 8080
CMD ["python", "motor.py"]
