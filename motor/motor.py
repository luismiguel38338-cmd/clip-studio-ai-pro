#!/usr/bin/env python3
"""
CLIP STUDIO AI PRO — motor de enlaces (LM Produce)

Servicio pequeño (solo biblioteca estándar de Python) que:
  1. Recibe un enlace de video o transmisión en vivo (YouTube y otros sitios
     que soporta yt-dlp) + inicio/fin + título + formato.
  2. Descarga SOLO el pedazo pedido con yt-dlp --download-sections
     (funciona en videos normales y en directos con DVR/repetición).
  3. Lo edita con ffmpeg: recorte de formato (9:16 / 1:1 / original)
     y título quemado en el video.
  4. Devuelve el MP4 listo para descargar.

Contrato con la página (index.html):
  POST /jobs            {url, start, end, title, format} -> {jobId}
  GET  /jobs/{jobId}    -> {status, progress, downloadUrl, error}
                           status: descargando | editando | listo | error
  GET  /files/{jobId}.mp4 -> el clip terminado
  GET  /                -> {ok: true, ...}  (salud del servicio)

Variables de entorno: PORT (8080), JOBS_DIR (/tmp/clip-jobs),
YTDLP_BIN (ruta a yt-dlp si no está en el PATH), FFMPEG_BIN, FFPROBE_BIN.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

PORT = int(os.environ.get("PORT", "8080"))
JOBS_DIR = Path(os.environ.get("JOBS_DIR", "/tmp/clip-jobs"))
JOBS_DIR.mkdir(parents=True, exist_ok=True)
FONT = Path(__file__).with_name("Oswald-SemiBold.ttf")
MAX_DURACION = 600  # segundos (10 minutos por clip)

YTDLP = os.environ.get("YTDLP_BIN") or shutil.which("yt-dlp") or "yt-dlp"
FFMPEG = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = os.environ.get("FFPROBE_BIN") or shutil.which("ffprobe") or "ffprobe"

trabajos = {}  # jobId -> {status, progress, downloadUrl, error}
candado = threading.Lock()


def actualizar(job_id, **kw):
    with candado:
        trabajos.setdefault(job_id, {}).update(kw)


def parse_tiempo(v):
    """Acepta segundos (90, 90.5) o texto min:seg / hora:min:seg."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    txt = str(v).strip()
    if not txt:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", txt):
        return float(txt)
    partes = txt.split(":")
    if len(partes) > 3:
        raise ValueError("tiempo no válido")
    total = 0.0
    for p in partes:
        total = total * 60 + float(p)
    return total


def dimensiones(fuente):
    try:
        out = subprocess.check_output(
            [FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", str(fuente)],
            text=True, timeout=30).strip()
        w, h = out.split(",")[:2]
        return int(w), int(h)
    except Exception:
        return 1280, 720


def correr_trabajo(job_id, url, start, end, title, formato):
    carpeta = JOBS_DIR / job_id
    carpeta.mkdir(parents=True, exist_ok=True)
    try:
        # ---------- 1) Descargar solo el pedazo ----------
        actualizar(job_id, status="descargando", progress=8, error=None, downloadUrl=None)
        plantilla = str(carpeta / "fuente.%(ext)s")
        cmd = [
            YTDLP, "--no-playlist", "--no-warnings",
            "--download-sections", f"*{start}-{end}",
            "--force-keyframes-at-cuts",
            "-f", "bv*[height<=720]+ba/b[height<=720]/b",
            "--merge-output-format", "mp4",
            "--newline",
            "-o", plantilla, url,
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1)
        cola = []
        for linea in proc.stdout:
            cola.append(linea.rstrip())
            cola = cola[-25:]
            m = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", linea)
            if m:
                pct = 8 + float(m.group(1)) * 0.47  # 8% -> 55%
                actualizar(job_id, progress=round(min(55, pct)))
        proc.wait()
        fuentes = sorted(carpeta.glob("fuente.*"))
        if proc.returncode != 0 or not fuentes:
            detalle = next((l for l in reversed(cola) if "ERROR" in l), cola[-1] if cola else "")
            raise RuntimeError(
                "No se pudo descargar ese pedazo del enlace. "
                "Revisa que el enlace sea público y que el tiempo exista en el video o directo. "
                f"Detalle: {detalle[:300]}")
        fuente = fuentes[0]

        # ---------- 2) Editar: formato + título ----------
        actualizar(job_id, status="editando", progress=60)
        vw, vh = dimensiones(fuente)
        if formato == "vertical":
            out_w, out_h = 720, 1280
            cadena = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280"
        elif formato == "cuadrado":
            out_w, out_h = 1080, 1080
            cadena = "scale=1080:1080:force_original_aspect_ratio=increase,crop=1080:1080"
        else:  # original
            out_w = min(1280, vw)
            out_w -= out_w % 2
            out_h = max(2, round(vh * out_w / vw / 2) * 2)
            cadena = f"scale={out_w}:{out_h}"

        if title:
            texto = carpeta / "texto.txt"
            texto.write_text(title, encoding="utf-8")
            fs = round(out_w * 0.085)
            cadena += (
                f",drawtext=fontfile={FONT}:textfile={texto}:expansion=none"
                f":fontsize={fs}:fontcolor=white:x=(w-text_w)/2:y=h-text_h-h*0.035"
                f":borderw=2:bordercolor=black@0.65:box=1:boxcolor=black@0.45"
                f":boxborderw={round(fs * 0.35)}"
            )

        salida = carpeta / "clip.mp4"
        duracion = max(0.5, end - start)

        def editar(con_audio):
            fc = f"[0:v]{cadena}[v]" + (";[0:a]anull[au]" if con_audio else "")
            args = [FFMPEG, "-y", "-i", str(fuente), "-filter_complex", fc,
                    "-map", "[v]"]
            if con_audio:
                args += ["-map", "[au]", "-c:a", "aac", "-b:a", "128k"]
            else:
                args += ["-an"]
            args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                     "-pix_fmt", "yuv420p", "-r", "30",
                     "-movflags", "+faststart", "-progress", "pipe:1",
                     str(salida)]
            p = subprocess.Popen(args, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True, bufsize=1)
            for linea in p.stdout:
                m = re.match(r"out_time_ms=(\d+)", linea.strip())
                if m:
                    hecho = int(m.group(1)) / 1_000_000
                    actualizar(job_id, progress=round(min(98, 60 + 38 * hecho / duracion)))
            p.wait()
            return p.returncode

        if editar(True) != 0 and editar(False) != 0:
            raise RuntimeError("La edición del clip falló en el motor.")

        for f in carpeta.glob("fuente.*"):
            f.unlink(missing_ok=True)
        actualizar(job_id, status="listo", progress=100,
                   downloadUrl=f"/files/{job_id}.mp4", error=None)
    except Exception as e:
        actualizar(job_id, status="error", progress=0, error=str(e)[:500])


class Manejador(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, codigo, obj):
        cuerpo = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        ruta = urlparse(self.path).path
        if ruta == "/":
            return self._json(200, {"ok": True, "servicio": "CLIP STUDIO AI PRO — motor de enlaces"})
        m = re.fullmatch(r"/jobs/([a-f0-9]+)", ruta)
        if m:
            with candado:
                t = trabajos.get(m.group(1))
            if not t:
                return self._json(404, {"error": "Trabajo no encontrado (puede que el motor se reinició)."})
            return self._json(200, t)
        m = re.fullmatch(r"/files/([a-f0-9]+)\.mp4", ruta)
        if m:
            archivo = JOBS_DIR / m.group(1) / "clip.mp4"
            if not archivo.exists():
                return self._json(404, {"error": "Clip no encontrado."})
            datos = archivo.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cross-Origin-Resource-Policy", "cross-origin")
            self.send_header("Content-Disposition", 'attachment; filename="clip-studio.mp4"')
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)
            return
        return self._json(404, {"error": "Ruta no encontrada."})

    def do_POST(self):
        ruta = urlparse(self.path).path
        if ruta != "/jobs":
            return self._json(404, {"error": "Ruta no encontrada."})
        try:
            largo = int(self.headers.get("Content-Length", 0))
            datos = json.loads(self.rfile.read(largo) or b"{}")
            url = str(datos.get("url", "")).strip()
            start = parse_tiempo(datos.get("start")) or 0.0
            end = parse_tiempo(datos.get("end"))
            title = str(datos.get("title", "")).strip()[:80]
            formato = str(datos.get("format", "vertical")).strip()
            if not re.match(r"https?://\S+", url):
                raise ValueError("El enlace no es válido (debe empezar con https://).")
            if end is None or end <= start:
                raise ValueError("El tiempo final debe ser mayor que el inicial.")
            if end - start > MAX_DURACION:
                raise ValueError("El clip no puede pasar de 10 minutos.")
            if formato not in ("vertical", "cuadrado", "original"):
                formato = "vertical"
        except Exception as e:
            return self._json(400, {"error": str(e)})
        job_id = uuid.uuid4().hex[:16]
        actualizar(job_id, status="descargando", progress=2, error=None, downloadUrl=None)
        threading.Thread(target=correr_trabajo,
                         args=(job_id, url, start, end, title, formato),
                         daemon=True).start()
        return self._json(202, {"jobId": job_id})


if __name__ == "__main__":
    print(f"CLIP STUDIO AI PRO motor escuchando en el puerto {PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Manejador).serve_forever()
