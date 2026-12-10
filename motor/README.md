# CLIP STUDIO AI PRO — Motor de enlaces

Servicio que hace el trabajo pesado de la pestaña **«Pegar enlace»**: recibe un
enlace de video o de transmisión en vivo (YouTube y demás sitios que soporta
yt-dlp), descarga **solo el pedazo pedido**, lo edita (formato 9:16 / 1:1 /
original + título quemado) y devuelve el MP4 listo.

La página web (Vercel) por sí sola no puede hacer esto: Vercel sirve páginas y
funciones cortas, no descargas ni edición de video. Por eso el motor vive en
un servicio aparte y la página le habla por API.

## Contrato con la página

| Llamada | Respuesta |
|---|---|
| `POST /jobs` con `{url, start, end, title, format}` | `{jobId}` |
| `GET /jobs/{jobId}` | `{status, progress, downloadUrl, error}` — status: `descargando` · `editando` · `listo` · `error` |
| `GET /files/{jobId}.mp4` | el clip terminado |
| `GET /` | `{ok: true}` (salud del servicio) |

`start`/`end` en segundos (también acepta texto `min:seg`). `format`:
`vertical`, `cuadrado` u `original`. Clip máximo: 10 minutos.

## Cómo desplegarlo (gratis o casi)

El motor es un contenedor Docker (`Dockerfile` incluido). Opciones:

1. **Render** (render.com) — «New Web Service», conecta el repo, elige Docker,
   plan Free. Ojo: el plan gratis duerme el servicio tras ~15 min sin uso; la
   primera petición tras dormir tarda ~1 minuto en despertar.
2. **Hugging Face Spaces** — Space tipo Docker; gratis y no duerme tan rápido.
   El puerto debe ser el que expone la variable `PORT` (el motor ya la lee).
3. **Railway / Fly.io** — crédito inicial gratis; luego unos pocos dólares/mes.
4. **Un VPS barato** — `docker build -t clip-motor . && docker run -d -p 8080:8080 clip-motor`
   detrás de HTTPS (Caddy/Nginx). La página está en HTTPS, así que el motor
   **debe** tener HTTPS o el navegador bloqueará las llamadas.

### Después de desplegar

En `index.html`, arriba del primer `<script>`, pega la dirección pública:

```js
const API_BASE = "https://tu-motor.onrender.com";
```

Y vuelve a publicar la página en Vercel. Sin eso, la pestaña de enlaces
muestra honestamente «Motor en conexión».

## Directos (LIVE): qué esperar

- Funciona mientras el directo tenga **DVR/repetición** (YouTube lo activa en
  la mayoría de directos): se puede pedir un pedazo ya transmitido.
- Si el directo acaba de empezar y pides un tiempo que aún no existe, el
  motor devuelve error claro.
- Tras terminar el directo, el video queda como VOD y funciona igual.

## Límites honestos

- Algunos videos (privados, con restricción de edad o de región, o protegidos)
  no se pueden descargar; el motor devuelve el error real de yt-dlp.
- YouTube a veces limita IPs de centros de datos («Sign in to confirm you're
  not a bot»). Si pasa en el hosting elegido, toca cambiar de proveedor o
  usar cookies de una cuenta (yt-dlp `--cookies`); no está activado por
  defecto.
- Los clips se guardan en disco temporal del servidor (`JOBS_DIR`); en planes
  gratis se borran al reiniciar. La página descarga el clip al teléfono, que
  es donde debe quedar.
- Uso personal: descarga solo contenido que tengas derecho a usar.

## Probar local

```bash
pip install yt-dlp   # y ffmpeg instalado en el sistema
python motor.py      # escucha en el puerto 8080
curl -X POST localhost:8080/jobs -H 'Content-Type: application/json' \
  -d '{"url":"https://www.youtube.com/watch?v=aqz-KE-bpKQ","start":10,"end":18,"title":"PRUEBA","format":"vertical"}'
```
