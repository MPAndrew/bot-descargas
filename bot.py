#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bot de Telegram para descargar "lo que sea" en tu NAS enviándoselo al bot.

Acepta:
  - Enlace a una web con torrents (p. ej. ficha de HD-Olimpo / cualquier tracker)
  - Enlace directo a un .torrent
  - Magnet o hash (btih) suelto
  - Enlace de vídeo/audio (YouTube, Twitter/X, Instagram, TikTok, Vimeo... todo lo que soporta yt-dlp)
  - Enlace directo a cualquier archivo (zip, pdf, mkv, iso...)
  - Ficheros enviados al bot (.torrent, .zip con torrents, o cualquier otro archivo)
  - Varios enlaces en el mismo mensaje

Si hay varias opciones (calidades de un torrent o de un vídeo) pregunta con botones.

Basado en https://github.com/tzinm/descargas-bcpt
"""

import asyncio
import io
import logging
import os
import re
import uuid
import zipfile
from os import environ
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, ContextTypes,
                          MessageHandler, filters)

try:
    import yt_dlp
except ImportError:          # el bot funciona igual para torrents sin yt-dlp
    yt_dlp = None

logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO,
                    handlers=[logging.StreamHandler(),
                              logging.FileHandler("/tmp/bot.log", encoding="utf-8")])
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

# --------------------------------------------------------------------------
# Configuración (variables de entorno)
# --------------------------------------------------------------------------
RUTA = environ.get("ruta", "/home/descargas")                  # carpeta caliente de torrents
RUTA_ARCHIVOS = environ.get("ruta_archivos", "/home/archivos")  # vídeos y archivos directos
COOKIES = environ.get("cookies", "")
RSSKEY = environ.get("rsskey", "")
API_TOKEN = environ.get("api_token", "")          # API de UNIT3D (HD-Olimpo): páginas "similar"
USER_AGENT = environ.get("user_agent",
                         "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
GUARDAR_MAGNET = environ.get("guardar_magnet", "si").lower() in ("si", "sí", "yes", "true", "1")
QBIT_URL = environ.get("qbit_url", "").rstrip("/")
QBIT_USER = environ.get("qbit_user", "")
QBIT_PASS = environ.get("qbit_pass", "")
MAX_TORRENT_BYTES = 10 * 1024 * 1024
MAX_CANDIDATOS = 15
TIMEOUT = 30


def leer_ids(prefijo):
    ids, i = [], 1
    while environ.get(f"{prefijo}{i}"):
        ids.append(int(environ[f"{prefijo}{i}"]))
        i += 1
    return ids


PERMITIDOS = set(leer_ids("usuario") + leer_ids("grupo"))


class Aviso(Exception):
    """Error que se muestra tal cual al usuario."""


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------
def tam(n):
    if n is None:
        return "?"
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or u == "TiB":
            return f"{n:.2f} {u}" if u != "B" else f"{n} B"
        n /= 1024


def limpiar(nombre, por_defecto="descarga"):
    nombre = os.path.basename(unquote(nombre or "")).strip().strip("'\"")
    nombre = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", nombre)
    return (nombre or f"{por_defecto}-{uuid.uuid4().hex[:8]}")[:200]


def nombre_torrent(nombre):
    nombre = limpiar(nombre)
    return nombre if nombre.lower().endswith(".torrent") else nombre + ".torrent"


def ruta_libre(carpeta, nombre):
    os.makedirs(carpeta, exist_ok=True)
    destino = os.path.join(carpeta, nombre)
    base, ext = os.path.splitext(destino)
    n = 1
    while os.path.exists(destino) or os.path.exists(destino + ".part"):
        destino = f"{base} ({n}){ext}"
        n += 1
    return destino


def calidad(texto):
    """Etiqueta corta de calidad a partir del nombre."""
    t = texto.lower()
    etiquetas = []
    for patron, etq in ((r"2160p|\b4k\b|uhd", "4K"), (r"1080p", "1080p"), (r"720p", "720p"),
                        (r"480p|\bsd\b", "480p"), (r"remux", "REMUX"), (r"\bhdr|dolby.?vision|\bdv\b", "HDR"),
                        (r"x265|hevc|h\.?265", "x265"), (r"bdrip|bluray|blu-ray", "BluRay"),
                        (r"web-?dl|webrip", "WEB")):
        if re.search(patron, t):
            etiquetas.append(etq)
    return " ".join(etiquetas)


def orden_calidad(texto):
    t = texto.lower()
    for i, p in enumerate((r"2160p|\b4k\b|uhd", r"1080p", r"720p", r"480p")):
        if re.search(p, t):
            return i
    return 9


# ---- bencode ---------------------------------------------------------------
def bdecode(data, i=0):
    c = data[i:i + 1]
    if c == b"i":
        j = data.index(b"e", i)
        return int(data[i + 1:j]), j + 1
    if c in (b"l", b"d"):
        i += 1
        res = [] if c == b"l" else {}
        while data[i:i + 1] != b"e":
            if c == b"l":
                v, i = bdecode(data, i)
                res.append(v)
            else:
                k, i = bdecode(data, i)
                v, i = bdecode(data, i)
                res[k] = v
        return res, i + 1
    if c.isdigit():
        j = data.index(b":", i)
        n = int(data[i:j])
        return data[j + 1:j + 1 + n], j + 1 + n
    raise ValueError("bencode inválido")


def info_torrent(data):
    """(nombre, tamaño_total) o None si no es un torrent."""
    if data[:1] != b"d" or b"4:info" not in data:
        return None
    try:
        d, _ = bdecode(data)
        info = d[b"info"]
    except Exception:
        return None
    nombre = info.get(b"name", b"").decode("utf-8", "replace")
    if b"length" in info:
        total = info[b"length"]
    else:
        total = sum(f.get(b"length", 0) for f in info.get(b"files", []))
    return nombre, total


# ---- HTTP ------------------------------------------------------------------
class RedireccionMagnet(Exception):
    def __init__(self, magnet):
        super().__init__("magnet")
        self.magnet = magnet


def sesion():
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    if COOKIES:
        s.headers["Cookie"] = COOKIES
    return s


def abrir(s, url, referer=None):
    """GET siguiendo redirecciones a mano (para cazar redirecciones a magnet:)."""
    headers = {"Referer": referer} if referer else {}
    for _ in range(10):
        r = s.get(url, headers=headers, timeout=TIMEOUT, stream=True, allow_redirects=False)
        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("Location", "")
            r.close()
            if loc.startswith("magnet:"):
                raise RedireccionMagnet(loc)
            url = urljoin(url, loc)
            continue
        r.raise_for_status()
        r.url_final = url
        return r
    raise Aviso("Demasiadas redirecciones.")


def leer(r, limite=MAX_TORRENT_BYTES):
    data = b""
    for chunk in r.iter_content(64 * 1024):
        data += chunk
        if len(data) > limite:
            break
    r.close()
    return data


def nombre_de_respuesta(r, url):
    cd = r.headers.get("Content-Disposition", "")
    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I) or \
        re.search(r'filename="?([^";]+)"?', cd, re.I)
    return limpiar(m.group(1) if m else urlparse(url).path)


# --------------------------------------------------------------------------
# Acciones: guardar torrent / magnet / archivo / vídeo
# --------------------------------------------------------------------------
def qbit_añadir(magnet=None, data=None, nombre=None):
    s = requests.Session()
    s.headers["Referer"] = QBIT_URL
    if QBIT_USER:
        r = s.post(f"{QBIT_URL}/api/v2/auth/login",
                   data={"username": QBIT_USER, "password": QBIT_PASS}, timeout=TIMEOUT)
        if r.text.strip() != "Ok.":
            raise Aviso("qBittorrent rechazó el usuario/contraseña.")
    if magnet:
        r = s.post(f"{QBIT_URL}/api/v2/torrents/add", data={"urls": magnet}, timeout=TIMEOUT)
    else:
        r = s.post(f"{QBIT_URL}/api/v2/torrents/add",
                   files={"torrents": (nombre, data, "application/x-bittorrent")}, timeout=TIMEOUT)
    r.raise_for_status()


def guardar_torrent(data, nombre):
    nombre = nombre_torrent(nombre)
    if QBIT_URL:
        qbit_añadir(data=data, nombre=nombre)
        return f"🧲 {nombre} → qBittorrent"
    destino = ruta_libre(RUTA, nombre)
    with open(destino, "wb") as f:
        f.write(data)
    return f"🧲 {os.path.basename(destino)}"


def nombre_magnet(magnet):
    m = re.search(r"[?&]dn=([^&]+)", magnet)
    if m:
        return unquote(m.group(1)).replace("+", " ")
    m = re.search(r"btih:([0-9a-zA-Z]+)", magnet)
    return m.group(1) if m else "magnet"


def guardar_magnet(magnet):
    nombre = nombre_magnet(magnet)
    if QBIT_URL:
        qbit_añadir(magnet=magnet)
        return f"🧲 {nombre} → qBittorrent"
    if not GUARDAR_MAGNET:
        raise Aviso("Es un magnet y <code>guardar_magnet</code> está desactivado.")
    destino = ruta_libre(RUTA, limpiar(nombre) + ".magnet")
    with open(destino, "w") as f:
        f.write(magnet)
    return f"🧲 {os.path.basename(destino)}"


def descargar_archivo(url, referer=None):
    """Descarga directa de cualquier archivo a RUTA_ARCHIVOS."""
    s = sesion()
    r = abrir(s, url, referer)
    destino = ruta_libre(RUTA_ARCHIVOS, nombre_de_respuesta(r, r.url_final))
    total = 0
    with open(destino + ".part", "wb") as f:
        for chunk in r.iter_content(1024 * 1024):
            f.write(chunk)
            total += len(chunk)
    os.rename(destino + ".part", destino)
    return f"📁 {os.path.basename(destino)} ({tam(total)})"


# ---- yt-dlp ----------------------------------------------------------------
def ytdlp_soporta(url):
    if not yt_dlp:
        return False
    for ie in yt_dlp.extractor.gen_extractor_classes():
        if ie.IE_NAME != "generic" and ie.suitable(url):
            return True
    return False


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
    os.makedirs(RUTA_ARCHIVOS, exist_ok=True)
    opts = {"quiet": True, "noplaylist": True,
            "outtmpl": os.path.join(RUTA_ARCHIVOS, "%(title).150B [%(id)s].%(ext)s")}
    if formato == "audio":
        opts.update({"format": "bestaudio/best",
                     "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}]})
    else:
        opts.update({"format": formato, "merge_output_format": "mp4"})
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    return f"🎬 {info.get('title', 'vídeo')}"


def ops_ytdlp(url, titulo, opciones):
    return [{"tipo": "ytdlp", "url": url, "formato": f, "etiqueta": e} for e, f in opciones]


# --------------------------------------------------------------------------
# Análisis de un enlace
# --------------------------------------------------------------------------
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
    return [u for _, u in torrents][:MAX_CANDIDATOS * 2], magnets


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


def poster_grande(url):
    return re.sub(r"/t/p/w\d+/", "/t/p/w500/", url or "") or None


def titulo_limpio(nombre):
    return re.split(r"\s*\[", nombre or "", maxsplit=1)[0].strip() or nombre


def unit3d_api(base):
    s = sesion()
    s.headers["Authorization"] = f"Bearer {API_TOKEN}"
    s.headers["Accept"] = "application/json"
    return s


def unit3d_torrent(base, tid, url):
    """Descarga un torrent por la API y devuelve (texto, ficha)."""
    r = unit3d_api(base).get(f"{base}/api/torrents/{tid}", timeout=TIMEOUT)
    r.raise_for_status()
    d = r.json()
    a = d.get("attributes") or d.get("data", {}).get("attributes") or d
    link = a.get("download_link") or (f"{base}/torrent/download/{tid}.{RSSKEY}" if RSSKEY else None)
    if not link:
        raise Aviso("La API no da enlace de descarga para ese torrent.")
    data = leer(abrir(sesion(), link))
    if not info_torrent(data):
        raise Aviso("La descarga no ha devuelto un .torrent válido.")
    hecho = guardar_torrent(data, info_torrent(data)[0] or a.get("name") or tid)
    tipo = " - ".join(x for x in (a.get("category"), a.get("resolution"), a.get("type"), tam(a.get("size"))) if x)
    ficha = {"poster": poster_grande((a.get("meta") or {}).get("poster")),
             "titulo": a.get("name") or tid, "uploader": a.get("uploader"),
             "tipo": tipo, "enlace": url}
    return hecho, ficha


def unit3d_similares(base, cat, tmdb):
    """Lista de versiones de una ficha 'similar' usando la API de UNIT3D."""
    s = unit3d_api(base)
    r = s.get(f"{base}/api/torrents/filter",
              params={"tmdbId": tmdb, "categories[]": cat, "perPage": 100, "api_token": API_TOKEN},
              timeout=TIMEOUT)
    r.raise_for_status()
    ops, ficha = [], None
    for t in r.json().get("data", []):
        a = t.get("attributes", {})
        if str(a.get("category_id", cat)) != str(cat):
            continue
        nombre = a.get("name", t.get("id", "?"))
        link = a.get("download_link") or (f"{base}/torrent/download/{t.get('id')}.{RSSKEY}" if RSSKEY else None)
        if not link:
            continue
        tipo = a.get("type") or ""
        res = a.get("resolution") or ""
        extras = [e for p_, e in ((r"\bdv\b|dolby.?vision", "DV"), (r"hdr", "HDR"), (r"atmos", "Atmos"),
                                  (r"\bdcp\b", "DCP")) if re.search(p_, nombre.lower())]
        etiqueta = " · ".join(x for x in (f"{tipo} {res}".strip(), tam(a.get("size")),
                                          f"{a.get('seeders', '?')}↑", " ".join(extras),
                                          a.get("uploader")) if x)
        if ficha is None:
            ficha = {"poster": poster_grande((a.get("meta") or {}).get("poster")),
                     "titulo": f"{titulo_limpio(nombre)}", "tipo": a.get("category") or ""}
        ops.append({"tipo": "torrent_url", "url": link, "nombre": nombre, "etiqueta": etiqueta,
                    "orden": (orden_calidad(res + " " + nombre), -(a.get("size") or 0))})
    ops.sort(key=lambda o: o["orden"])
    return ops, ficha


def analizar(url):
    """
    Devuelve ("hecho", texto) o ("elegir", pregunta, [opciones]).
    """
    # Vídeo de un sitio conocido (YouTube, X, Instagram...)
    if ytdlp_soporta(url):
        titulo, opciones = ytdlp_opciones(url)
        return ("elegir", f"¿En qué calidad quieres «{titulo}»?", ops_ytdlp(url, titulo, opciones))

    s = sesion()
    p = urlparse(url)

    # Página de "similares" de UNIT3D: /torrents/similar/<categoria>.<tmdb>
    m = re.search(r"/torrents/similar/(\d+)\.(\d+)", p.path)
    if m and API_TOKEN:
        ops, ficha = unit3d_similares(f"{p.scheme}://{p.netloc}", m.group(1), m.group(2))
        if ficha:
            ficha["enlace"] = url
        if len(ops) == 1:
            return ("hecho", ejecutar(ops[0]), ficha)
        if ops:
            return ("elegir", f"Hay {len(ops)} versiones. ¿Cuál quieres?", ops, ficha)
        raise Aviso("La API no ha devuelto ninguna versión para esa ficha.")

    # Atajo trackers UNIT3D (HD-Olimpo...): /torrents/<id>
    m = re.search(r"/torrents?/(?:download/)?(\d+)", p.path)
    if m:
        base, tid = f"{p.scheme}://{p.netloc}", m.group(1)
        if API_TOKEN:
            try:
                hecho, ficha = unit3d_torrent(base, tid, url)
                return ("hecho", hecho, ficha)
            except Exception as e:
                log.info("API UNIT3D no disponible para %s (%s); pruebo descarga directa", tid, e)
        directos = ([f"{base}/torrent/download/{tid}.{RSSKEY}"] if RSSKEY else []) + \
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
        r.close()
        return ("hecho", descargar_archivo(url))   # cualquier otro archivo

    # Es una página web: buscar torrents y magnets
    html = leer(r).decode(r.encoding or "utf-8", "replace")
    candidatos, magnets = buscar_enlaces(html, r.url_final)
    opciones, vistos = [], set()
    for cu in candidatos:
        if len(opciones) >= MAX_CANDIDATOS:
            break
        try:
            rr = abrir(s, cu, referer=r.url_final)
            if "html" in rr.headers.get("Content-Type", "").lower():
                rr.close()
                continue
            d = leer(rr)
        except RedireccionMagnet as rm:
            magnets.append(rm.magnet)
            continue
        except Exception as e:
            log.info("Candidato descartado %s: %s", cu, e)
            continue
        if info_torrent(d):
            o = op_torrent(d, nombre_de_respuesta(rr, rr.url_final))
            if o["nombre"] not in vistos:
                vistos.add(o["nombre"])
                opciones.append(o)

    if not opciones:   # sin .torrent: probar magnets
        opciones = [op_magnet(m) for m in dict.fromkeys(magnets)][:MAX_CANDIDATOS]

    if len(opciones) == 1:
        return ("hecho", ejecutar(opciones[0]))
    if opciones:
        opciones.sort(key=lambda o: o["orden"])
        return ("elegir", f"He encontrado {len(opciones)} opciones. ¿Cuál quieres?", opciones)

    # Última oportunidad: vídeo incrustado en la página
    if yt_dlp:
        try:
            titulo, ops = ytdlp_opciones(url)
            return ("elegir", f"He encontrado un vídeo: «{titulo}». ¿Qué calidad?",
                    ops_ytdlp(url, titulo, ops))
        except Exception:
            pass
    raise Aviso("No he encontrado nada que descargar en esa página. "
                "Si la web requiere login, revisa <code>api_token</code>, <code>rsskey</code> o <code>cookies</code>.")


def ejecutar(op):
    if op["tipo"] == "torrent":
        return guardar_torrent(op["data"], op["nombre"])
    if op["tipo"] == "torrent_url":
        d = leer(abrir(sesion(), op["url"]))
        if not info_torrent(d):
            raise Aviso("La descarga no ha devuelto un .torrent válido.")
        return guardar_torrent(d, info_torrent(d)[0] or op["nombre"])
    if op["tipo"] == "magnet":
        return guardar_magnet(op["magnet"])
    if op["tipo"] == "ytdlp":
        return ytdlp_descargar(op["url"], op["formato"])
    raise Aviso("Opción desconocida")


# --------------------------------------------------------------------------
# Telegram
# --------------------------------------------------------------------------
def autorizado(update: Update) -> bool:
    return bool(update.effective_chat) and update.effective_chat.id in PERMITIDOS


def extraer_elementos(msg):
    """Todos los enlaces, magnets y hashes del mensaje (texto o pie)."""
    texto = msg.text or msg.caption or ""
    items = []
    for ent in tuple(msg.entities or ()) + tuple(msg.caption_entities or ()):
        if ent.type == "text_link":
            items.append(ent.url)
    items += re.findall(r"(?:https?://|magnet:\?)[^\s<>\"']+", texto)
    for h in re.findall(r"\b([0-9a-fA-F]{40}|[A-Z2-7]{32})\b", texto):
        if f"btih:{h}" not in texto:
            items.append(f"magnet:?xt=urn:btih:{h}")
    return list(dict.fromkeys(items))


def esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def responder(aviso, msg, texto, **kw):
    """Edita el mensaje de 'Procesando…'; si Telegram no deja, manda uno nuevo."""
    try:
        await aviso.edit_text(texto, **kw)
    except Exception as e:
        log.warning("No se pudo editar el mensaje (%s); envío uno nuevo", e)
        try:
            await msg.reply_text(texto, **kw)
        except Exception as e2:
            log.warning("Tampoco con formato (%s); envío texto plano", e2)
            kw.pop("parse_mode", None)
            await msg.reply_text(re.sub(r"<[^>]+>", "", texto), **kw)


def texto_ficha(f, extra=""):
    lineas = [f"<b>{esc(f.get('titulo') or '')}</b>", ""]
    if f.get("uploader"):
        lineas.append(f"⬆️ Uploader: {esc(f['uploader'])}")
    if f.get("tipo"):
        lineas.append(f"⚙️ Tipo: {esc(f['tipo'])}")
    if f.get("enlace"):
        lineas.append(f"🔗 Enlace: {esc(f['enlace'])}")
    if extra:
        lineas += ["", extra]
    return "\n".join(lineas)[:1024]


async def enviar_ficha(aviso, msg, ficha, extra="", markup=None):
    """Sustituye el 'Procesando…' por la carátula con los datos (o texto si no hay carátula)."""
    texto = texto_ficha(ficha, extra)
    try:
        if ficha.get("poster"):
            await msg.reply_photo(ficha["poster"], caption=texto, parse_mode=ParseMode.HTML,
                                  reply_markup=markup)
        else:
            await msg.reply_text(texto, parse_mode=ParseMode.HTML, reply_markup=markup,
                                 disable_web_page_preview=True)
        try:
            await aviso.delete()
        except Exception:
            pass
    except Exception as e:
        log.warning("No se pudo enviar la ficha (%s)", e)
        await responder(aviso, msg, texto, parse_mode=ParseMode.HTML, reply_markup=markup)


async def procesar_item(item, msg, context):
    log.info("Procesando %s", re.sub(r"\.[0-9a-f]{32}", ".***", item))
    aviso = await msg.reply_text("🔎 Procesando…")
    try:
        if item.startswith("magnet:"):
            res = ("hecho", await asyncio.to_thread(guardar_magnet, item))
        else:
            res = await asyncio.to_thread(analizar, item)
    except Aviso as e:
        await responder(aviso, msg, f"⚠️ {e}", parse_mode=ParseMode.HTML)
        return
    except requests.HTTPError as e:
        await responder(aviso, msg, f"⚠️ La web respondió con error {e.response.status_code}.")
        return
    except Exception as e:
        log.exception("Error procesando %s", item)
        await responder(aviso, msg, f"⚠️ No he podido procesarlo: {esc(str(e))[:300]}",
                              parse_mode=ParseMode.HTML)
        return

    log.info("Resultado: %s", res[0] if res[0] != "hecho" else res[1])
    if res[0] == "hecho":
        if len(res) > 2 and res[2]:
            await enviar_ficha(aviso, msg, res[2], "✅ Añadido a descargas")
        else:
            await responder(aviso, msg, f"✅ {esc(res[1])}", parse_mode=ParseMode.HTML)
        return

    pregunta, opciones = res[1], res[2]
    ficha = res[3] if len(res) > 3 else None
    clave = uuid.uuid4().hex[:10]
    context.bot_data[clave] = opciones
    botones = [[InlineKeyboardButton(o["etiqueta"][:64], callback_data=f"{clave}|{i}")]
               for i, o in enumerate(opciones)]
    if opciones[0]["tipo"] != "ytdlp":
        botones.append([InlineKeyboardButton("📥 Todos", callback_data=f"{clave}|all")])
    botones.append([InlineKeyboardButton("❌ Cancelar", callback_data=f"{clave}|no")])
    if ficha:
        await enviar_ficha(aviso, msg, ficha, markup=InlineKeyboardMarkup(botones))
    else:
        await responder(aviso, msg, pregunta, reply_markup=InlineKeyboardMarkup(botones))


async def recibir_texto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not autorizado(update):
        await msg.reply_text("No tienes permisos suficientes para utilizar el bot")
        return
    items = extraer_elementos(msg)
    if not items:
        await msg.reply_text("Envíame un enlace, un magnet, un hash o un archivo.")
        return
    for item in items:
        await procesar_item(item, msg, context)


async def editar_eleccion(q, texto):
    """Pone el resultado bajo la ficha (foto o texto) y quita los botones."""
    m = q.message
    try:
        if m.photo:
            base = m.caption_html or ""
            await q.edit_message_caption(caption=(base + "\n\n" + texto)[:1024], parse_mode=ParseMode.HTML)
        else:
            await q.edit_message_text(texto, parse_mode=ParseMode.HTML)
    except Exception as e:
        log.warning("No se pudo editar la elección (%s)", e)
        await m.reply_text(re.sub(r"<[^>]+>", "", texto))


async def elegir(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not autorizado(update):
        return
    clave, sel = q.data.split("|", 1)
    opciones = context.bot_data.pop(clave, None)
    if sel == "no":
        await editar_eleccion(q, "❌ Cancelado.")
        return
    if not opciones:
        await editar_eleccion(q, "⌛ Esta selección ha caducado, vuelve a enviar el enlace.")
        return
    elegidos = opciones if sel == "all" else [opciones[int(sel)]]
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    try:
        hechos = [await asyncio.to_thread(ejecutar, o) for o in elegidos]
    except Exception as e:
        log.exception("Error al ejecutar opción")
        await editar_eleccion(q, f"⚠️ Error: {esc(str(e))[:300]}")
        return
    await editar_eleccion(q, "✅ " + "\n✅ ".join(esc(h) for h in hechos))


async def recibir_fichero(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cualquier archivo enviado al bot (.torrent, .zip con torrents, vídeo, documento...)."""
    msg = update.effective_message
    if not autorizado(update):
        await msg.reply_text("No tienes permisos suficientes para utilizar el bot")
        return
    if msg.photo:   # fotos (pósters): no se guardan, solo se procesan los enlaces del texto
        for item in extraer_elementos(msg):
            await procesar_item(item, msg, context)
        return
    adj = msg.document or msg.video or msg.audio or msg.voice
    if adj is None or (msg.document and (msg.document.mime_type or "").startswith("image/")):
        for item in extraer_elementos(msg):   # imagen enviada como archivo: tampoco se guarda
            await procesar_item(item, msg, context)
        return
    nombre = getattr(adj, "file_name", None) or f"{type(adj).__name__.lower()}-{adj.file_unique_id}"
    try:
        f = await context.bot.get_file(adj.file_id)
    except Exception:
        await msg.reply_text("⚠️ Telegram no deja a los bots bajar archivos de más de 20 MB. "
                             "Envíame mejor el enlace.")
        return
    data = bytes(await f.download_as_bytearray())

    hechos = []
    if info_torrent(data):
        hechos.append(guardar_torrent(data, nombre))
    elif data[:2] == b"PK" and nombre.lower().endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for n in zf.namelist():
                if n.lower().endswith(".torrent"):
                    contenido = zf.read(n)
                    if info_torrent(contenido):
                        hechos.append(guardar_torrent(contenido, os.path.basename(n)))
    if not hechos:   # archivo normal (o zip sin torrents)
        destino = ruta_libre(RUTA_ARCHIVOS, limpiar(nombre))
        with open(destino, "wb") as fh:
            fh.write(data)
        hechos.append(f"📁 {os.path.basename(destino)} ({tam(len(data))})")
    await msg.reply_text("✅ " + "\n✅ ".join(esc(h) for h in hechos), parse_mode=ParseMode.HTML)

    if msg.caption:   # enlaces en el pie del archivo
        for item in extraer_elementos(msg):
            await procesar_item(item, msg, context)


async def error(update, context):
    log.warning("Update %s causó error %s", update, context.error)


def main():
    if not PERMITIDOS:
        raise SystemExit("Define al menos la variable usuario1 (o grupo1).")
    app = Application.builder().token(environ["token"]).concurrent_updates(True).build()
    app.add_handler(MessageHandler(filters.Document.ALL | filters.VIDEO | filters.AUDIO
                                   | filters.VOICE | filters.PHOTO, recibir_fichero))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, recibir_texto))
    app.add_handler(CallbackQueryHandler(elegir))
    app.add_error_handler(error)
    log.info("Bot iniciado. Torrents → %s | Archivos → %s | yt-dlp: %s",
             RUTA, RUTA_ARCHIVOS, "sí" if yt_dlp else "no")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
