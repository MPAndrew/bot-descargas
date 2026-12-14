"""Funciones auxiliares sin dependencias de red ni de Telegram."""

import os
import re
import uuid
from urllib.parse import unquote

import config as C


class Aviso(Exception):
    """Error que se muestra tal cual al usuario."""


# ---- Texto y nombres ---------------------------------------------------------
def tam(n):
    if n is None:
        return "?"
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or u == "TiB":
            return f"{n:.2f} {u}" if u != "B" else f"{int(n)} B"
        n /= 1024


def esc(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def limpiar(nombre, por_defecto="descarga"):
    nombre = os.path.basename(unquote(nombre or "")).strip().strip("'\"")
    nombre = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", nombre)
    nombre = nombre.lstrip(".")          # sin ficheros ocultos ni "." / ".."
    return recortar(nombre or f"{por_defecto}-{uuid.uuid4().hex[:8]}")


def recortar(nombre, max_bytes=180):
    """
    Recorta a max_bytes en UTF-8 conservando la extensión. Los sistemas de archivos admiten
    255 bytes, no 255 caracteres: un título con acentos o en japonés los supera antes.
    Se deja margen para ".torrent", ".part" y " (12)".
    """
    if len(nombre.encode("utf-8")) <= max_bytes:
        return nombre
    base, ext = os.path.splitext(nombre)
    if len(ext.encode("utf-8")) > 20:
        base, ext = nombre, ""
    sitio = max_bytes - len(ext.encode("utf-8"))
    base = base.encode("utf-8")[:sitio].decode("utf-8", "ignore").rstrip()
    return base + ext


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


def enmascarar(texto):
    """Oculta claves conocidas y cualquier rsskey/api_token que aparezca en una URL."""
    texto = str(texto)
    for s in C.secretos():
        texto = texto.replace(s, "***")
    texto = re.sub(r"(/torrent/download/\d+\.)[0-9A-Za-z]{16,}", r"\1***", texto)
    texto = re.sub(r"(?i)(api_token=|passwd=|password=|_sid=)[^&\s'\"]+", r"\1***", texto)
    texto = re.sub(r"(?i)(Bearer\s+)[^\s'\"]+", r"\1***", texto)
    texto = re.sub(r"bot\d+:[A-Za-z0-9_-]{30,}", "bot***", texto)
    return texto


# ---- Calidad -----------------------------------------------------------------
_RES = ((r"2160p|\b4k\b|\buhd\b", "4K"), (r"1080p", "1080p"), (r"720p", "720p"), (r"480p|576p|\bsd\b", "480p"))


def calidad(texto):
    """Etiqueta corta de calidad a partir del nombre."""
    t = (texto or "").lower()
    etiquetas = []
    for patron, etq in _RES + ((r"remux", "REMUX"), (r"\bhdr|dolby.?vision|\bdv\b", "HDR"),
                               (r"x265|hevc|h\.?265", "x265"), (r"bdrip|bluray|blu-ray", "BluRay"),
                               (r"web-?dl|webrip", "WEB")):
        if re.search(patron, t) and etq not in etiquetas:
            etiquetas.append(etq)
    return " ".join(etiquetas)


def orden_calidad(texto):
    t = (texto or "").lower()
    for i, (p, _) in enumerate(_RES):
        if re.search(p, t):
            return i
    return 9


def es_serie(nombre="", categoria=""):
    """Decide si un torrent es de una serie por su categoría o por su nombre."""
    c = (categoria or "").lower()
    if re.search(r"serie|\btv\b|anime|docuserie", c):
        return True
    if re.search(r"pel[ií]cula|movie|film|cine", c):
        return False
    return bool(re.search(r"\bS\d{1,2}(E\d{1,3})?\b|\btemporada\b|\bseason\b", nombre or "", re.I))


# ---- bencode -----------------------------------------------------------------
def bdecode(data, i=0, nivel=0):
    if nivel > 50:
        raise ValueError("bencode demasiado anidado")
    c = data[i:i + 1]
    if c == b"i":
        j = data.index(b"e", i)
        return int(data[i + 1:j]), j + 1
    if c in (b"l", b"d"):
        i += 1
        res = [] if c == b"l" else {}
        while data[i:i + 1] != b"e":
            if i >= len(data):
                raise ValueError("bencode truncado")
            if c == b"l":
                v, i = bdecode(data, i, nivel + 1)
                res.append(v)
            else:
                k, i = bdecode(data, i, nivel + 1)
                v, i = bdecode(data, i, nivel + 1)
                res[k] = v
        return res, i + 1
    if c.isdigit():
        j = data.index(b":", i)
        n = int(data[i:j])
        if j + 1 + n > len(data):
            raise ValueError("bencode truncado")
        return data[j + 1:j + 1 + n], j + 1 + n
    raise ValueError("bencode inválido")


def info_torrent(data):
    """(nombre, tamaño_total) o None si no es un torrent."""
    if not data or data[:1] != b"d" or b"4:info" not in data:
        return None
    try:
        d, _ = bdecode(data)
        info = d[b"info"]
    except Exception:
        return None
    if not isinstance(info, dict):
        return None
    nombre = info.get(b"name", b"")
    nombre = nombre.decode("utf-8", "replace") if isinstance(nombre, bytes) else ""
    if b"length" in info:
        total = info[b"length"]
    else:
        total = sum(f.get(b"length", 0) for f in info.get(b"files", []) if isinstance(f, dict))
    return nombre, total


# ---- Mensajes ----------------------------------------------------------------
_HASH = re.compile(r"(?<![0-9A-Za-z])([0-9a-fA-F]{40}|[A-Z2-7]{32})(?![0-9A-Za-z])")
_IMDB_SUELTO = re.compile(r"(?<![\w/])(tt\d{6,9})\b")


def extraer_elementos(texto, enlaces_ocultos=()):
    """Todos los enlaces, magnets, hashes e IDs de IMDb de un texto."""
    texto = texto or ""
    items = [u for u in enlaces_ocultos if re.match(r"(?i)(https?://|magnet:\?)", u or "")]
    items += [u.rstrip(").,;]") for u in re.findall(r"(?:https?://|magnet:\?)[^\s<>\"']+", texto)]
    for h in _HASH.findall(texto):
        if f"btih:{h}" not in texto:
            items.append(f"magnet:?xt=urn:btih:{h}")
    for tt in _IMDB_SUELTO.findall(texto):
        items.append(f"https://www.imdb.com/title/{tt}/")
    return list(dict.fromkeys(items))
