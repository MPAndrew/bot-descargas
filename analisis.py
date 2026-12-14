"""Qué hacer con cada enlace: decide entre tracker, torrent, magnet, vídeo o archivo."""

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

import config as C
import unit3d
from destinos import descargar_archivo, guardar_magnet, guardar_torrent, nombre_magnet
from red import RedireccionMagnet, abrir, base_de, leer, nombre_de_respuesta, sesion
from utilidades import Aviso, calidad, esc, info_torrent, orden_calidad, tam

try:
    import yt_dlp
except ImportError:          # el bot funciona igual para torrents sin yt-dlp
    yt_dlp = None

log = logging.getLogger("bot.analisis")


# ---- yt-dlp -----------------------------------------------------------------------
_extractores = None


def ytdlp_soporta(url):
    global _extractores
    if not yt_dlp:
        return False
    if _extractores is None:
        _extractores = [ie for ie in yt_dlp.extractor.gen_extractor_classes() if ie.IE_NAME != "generic"]
    return any(ie.suitable(url) for ie in _extractores)


def ytdlp_opciones(url):
    """Devuelve (titulo, [(etiqueta, formato)]) para elegir calidad."""
    opts = {"quiet": True, "noplaylist": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    titulo = info.get("title") or "vídeo"
    alturas = sorted({f["height"] for f in info.get("formats") or []
                      if f.get("height") and f.get("vcodec") not in (None, "none")}, reverse=True)
    opciones = [(f"🎬 {h}p", f"bestvideo[height<={h}]+bestaudio/best[height<={h}]") for h in alturas[:5]]
    if not opciones:
        opciones.append(("🎬 Mejor calidad", "bestvideo+bestaudio/best"))
    opciones.append(("🎵 Solo audio (mp3)", "audio"))
    return titulo, opciones


def ytdlp_descargar(url, formato):
    from destinos import comprobar_espacio
    comprobar_espacio(C.RUTA_ARCHIVOS, 0)
    opts = {"quiet": True, "noplaylist": True,
            "outtmpl": os.path.join(C.RUTA_ARCHIVOS, "%(title).150B [%(id)s].%(ext)s")}
    if C.MAX_DESCARGA_GB:
        opts["max_filesize"] = C.MAX_DESCARGA_GB * 1024 ** 3
    if formato == "audio":
        opts.update({"format": "bestaudio/best",
                     "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}]})
    else:
        opts.update({"format": formato, "merge_output_format": "mp4"})
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    return f"🎬 {info.get('title', 'vídeo')}"


def ops_ytdlp(url, opciones):
    return [{"tipo": "ytdlp", "url": url, "formato": f, "etiqueta": e} for e, f in opciones]


# ---- Opciones de torrent ------------------------------------------------------------
def op_torrent(data, nombre_alt):
    nombre, total = info_torrent(data)
    nombre = nombre or nombre_alt
    etq = calidad(nombre)
    return {"tipo": "torrent", "data": data, "nombre": nombre,
            "etiqueta": f"{etq + ' · ' if etq else ''}{tam(total)} · {nombre}",
            "orden": (orden_calidad(nombre), -(total or 0))}


def op_magnet(m):
    n = nombre_magnet(m)
    etq = calidad(n)
    return {"tipo": "magnet", "magnet": m, "etiqueta": f"{etq + ' · ' if etq else ''}{n}",
            "orden": (orden_calidad(n), 0)}


def ejecutar(op):
    if op["tipo"] == "torrent":
        return guardar_torrent(op["data"], op["nombre"])
    if op["tipo"] == "torrent_url":
        return unit3d.descargar(op)
    if op["tipo"] == "magnet":
        return guardar_magnet(op["magnet"])
    if op["tipo"] == "ytdlp":
        return ytdlp_descargar(op["url"], op["formato"])
    raise Aviso("Opción desconocida")


# ---- Páginas web genéricas --------------------------------------------------------------
def buscar_enlaces(html, base_url):
    soup = BeautifulSoup(html, "html.parser")
    torrents, magnets, vistos = [], [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        texto = " ".join(a.get_text(" ", strip=True).split())[:80]
        if href.startswith("magnet:"):
            if href not in vistos:
                vistos.add(href)
                magnets.append(href)
            continue
        url = urljoin(base_url, href)
        if urlparse(url).scheme not in ("http", "https"):
            continue
        h = href.lower()
        pista = (h.split("?")[0].endswith(".torrent") or "download" in h or "descarga" in h
                 or "torrent" in h or "torrent" in texto.lower() or "descarg" in texto.lower())
        if pista and url not in vistos and url.rstrip("/") != base_url.rstrip("/"):
            vistos.add(url)
            prioridad = 0 if h.split("?")[0].endswith(".torrent") else 1
            torrents.append((prioridad, url))
    torrents.sort(key=lambda t: t[0])
    return [u for _, u in torrents][:C.MAX_CANDIDATOS * 2], magnets


def _probar_candidato(s, cu, referer):
    """Devuelve ('torrent', op) / ('magnet', magnet) / None."""
    try:
        rr = abrir(s, cu, referer=referer)
        if "html" in rr.headers.get("Content-Type", "").lower():
            rr.close()
            return None
        d = leer(rr)
    except RedireccionMagnet as rm:
        return ("magnet", rm.magnet)
    except Exception as e:
        log.info("Candidato descartado %s: %s", cu, e)
        return None
    if info_torrent(d):
        return ("torrent", op_torrent(d, nombre_de_respuesta(rr, rr.url_final)))
    return None


def _pagina(s, r, url):
    html = leer(r).decode(r.encoding or "utf-8", "replace")
    candidatos, magnets = buscar_enlaces(html, r.url_final)
    opciones, vistos = [], set()
    with ThreadPoolExecutor(max_workers=6) as pool:     # en paralelo: antes podía tardar minutos
        for res in pool.map(lambda cu: _probar_candidato(sesion(), cu, r.url_final), candidatos):
            if not res:
                continue
            if res[0] == "magnet":
                magnets.append(res[1])
            elif res[1]["nombre"] not in vistos and len(opciones) < C.MAX_CANDIDATOS:
                vistos.add(res[1]["nombre"])
                opciones.append(res[1])

    if not opciones:   # sin .torrent: probar magnets
        opciones = [op_magnet(m) for m in dict.fromkeys(magnets)][:C.MAX_CANDIDATOS]
    if len(opciones) == 1:
        return ("hecho", ejecutar(opciones[0]))
    if opciones:
        opciones.sort(key=lambda o: o["orden"])
        return ("elegir", f"He encontrado {len(opciones)} opciones. ¿Cuál quieres?", opciones)

    if yt_dlp:         # última oportunidad: vídeo incrustado en la página
        try:
            titulo, ops = ytdlp_opciones(url)
            return ("elegir", f"He encontrado un vídeo: «{titulo}». ¿Qué calidad?", ops_ytdlp(url, ops))
        except Exception:
            pass
    raise Aviso("No he encontrado nada que descargar en esa página. "
                "Si la web requiere login, revisa <code>api_token</code>, <code>rsskey</code> o <code>cookies</code>.")


# ---- Punto de entrada -----------------------------------------------------------------------
_IMDB = re.compile(r"imdb\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?title/tt(\d{6,9})", re.I)
_TMDB = re.compile(r"themoviedb\.org/(movie|tv)/(\d+)", re.I)


def resultado_busqueda(ops, ficha, que):
    if not ops:
        raise Aviso(f"No hay nada en el tracker para «{esc(que)}».")
    if ficha:
        return ("elegir", f"Hay {len(ops)} versiones. ¿Cuál quieres?", ops, ficha)
    return ("elegir", f"He encontrado {len(ops)} resultados para «{que}». ¿Cuál quieres?", ops)


def analizar(url):
    """
    Devuelve ("hecho", texto[, ficha]) o ("elegir", pregunta, [opciones][, ficha]).
    """
    # Enlaces de IMDb y TMDB: versiones disponibles en el tracker
    m = _IMDB.search(url)
    if m and C.TRACKER and C.API_TOKEN:
        ops, ficha = unit3d.por_id_externo(imdb=m.group(1))
        return resultado_busqueda(ops, ficha, f"tt{m.group(1)}")
    m = _TMDB.search(url)
    if m and C.TRACKER and C.API_TOKEN:
        ops, ficha = unit3d.por_id_externo(tmdb=m.group(2))
        return resultado_busqueda(ops, ficha, f"TMDB {m.group(2)}")

    # Vídeo de un sitio conocido (YouTube, X, Instagram...)
    if ytdlp_soporta(url):
        titulo, opciones = ytdlp_opciones(url)
        return ("elegir", f"¿En qué calidad quieres «{titulo}»?", ops_ytdlp(url, opciones))

    s = sesion()

    # Rutas de UNIT3D, solo en los dominios de tracker_url
    ruta = unit3d.ruta_unit3d(url)
    base = base_de(url)
    if ruta and ruta[0] == "similar" and C.API_TOKEN:
        ops, ficha = unit3d.similares(base, ruta[1], ruta[2], url)
        if len(ops) == 1:
            return ("hecho", ejecutar(ops[0]), ficha)
        if ops:
            return ("elegir", f"Hay {len(ops)} versiones. ¿Cuál quieres?", ops, ficha)
        raise Aviso("La API no ha devuelto ninguna versión para esa ficha.")

    if ruta and ruta[0] == "torrent":
        tid = ruta[1]
        if C.API_TOKEN:
            try:
                op, ficha = unit3d.ficha_torrent(base, tid, url)
            except Exception as e:
                log.info("API UNIT3D no disponible para %s (%s); pruebo descarga directa", tid, e)
            else:          # los errores al entregarlo (Download Station...) sí se muestran
                return ("hecho", ejecutar(op), ficha)
        directos = ([f"{base}/torrent/download/{tid}.{C.RSSKEY}"] if C.RSSKEY else []) + \
                   [f"{base}/torrents/download/{tid}"]
        for du in directos:
            try:
                d = leer(abrir(s, du, referer=url))
            except Exception as e:
                log.info("Descarga directa UNIT3D fallida (%s): %s", tid, e)
                continue
            if info_torrent(d):
                o = op_torrent(d, tid)
                return ("hecho", guardar_torrent(o["data"], o["nombre"]))

    try:
        r = abrir(s, url)
    except RedireccionMagnet as rm:
        return ("hecho", guardar_magnet(rm.magnet))

    ctype = r.headers.get("Content-Type", "").lower()
    if "html" not in ctype:
        primero = next(r.iter_content(64 * 1024), b"")
        if primero[:1] == b"d" and ("bittorrent" in ctype or b"4:info" in primero
                                     or urlparse(r.url_final).path.lower().endswith(".torrent")):
            data = primero + leer(r)
            if info_torrent(data):
                o = op_torrent(data, nombre_de_respuesta(r, r.url_final))
                return ("hecho", guardar_torrent(o["data"], o["nombre"]))
            raise Aviso("Parecía un .torrent pero no es válido.")
        return ("hecho", descargar_archivo(url, r=r, primero=primero))   # cualquier otro archivo

    return _pagina(s, r, url)


def buscar(texto):
    ops, ficha, que = unit3d.buscar(texto)
    return resultado_busqueda(ops, ficha, que)
