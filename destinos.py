"""Dónde acaba cada cosa: Download Station, qBittorrent, carpeta vigilada o carpeta de archivos."""

import logging
import os
import re
import shutil
import threading
from urllib.parse import unquote

import requests

import config as C
import seguimiento
import synology
from red import abrir, nombre_de_respuesta, sesion
from utilidades import Aviso, es_serie, limpiar, nombre_torrent, ruta_libre, tam

log = logging.getLogger("bot.destinos")


# ---- qBittorrent --------------------------------------------------------------
_qbit = None
_qbit_lock = threading.Lock()


def _qbit_login(s):
    r = s.post(f"{C.QBIT_URL}/api/v2/auth/login",
               data={"username": C.QBIT_USER, "password": C.QBIT_PASS}, timeout=C.TIMEOUT)
    if r.text.strip() != "Ok.":
        raise Aviso("qBittorrent rechazó el usuario/contraseña.")


def qbit_añadir(magnet=None, data=None, nombre=None):
    global _qbit
    with _qbit_lock:
        for intento in (1, 2):
            if _qbit is None:
                _qbit = requests.Session()
                _qbit.headers["Referer"] = C.QBIT_URL
                if C.QBIT_USER:
                    _qbit_login(_qbit)
            if magnet:
                r = _qbit.post(f"{C.QBIT_URL}/api/v2/torrents/add", data={"urls": magnet}, timeout=C.TIMEOUT)
            else:
                r = _qbit.post(f"{C.QBIT_URL}/api/v2/torrents/add",
                               files={"torrents": (nombre, data, "application/x-bittorrent")},
                               timeout=C.TIMEOUT)
            if r.status_code == 403 and intento == 1:      # sesión caducada
                _qbit = None
                continue
            r.raise_for_status()
            if r.text.strip() == "Fails.":
                raise Aviso("qBittorrent ha rechazado el torrent (¿ya estaba añadido?).")
            return


# ---- Torrents y magnets -------------------------------------------------------
def nombre_magnet(magnet):
    m = re.search(r"[?&]dn=([^&]+)", magnet)
    if m:
        return unquote(m.group(1).replace("+", " "))
    m = re.search(r"btih:([0-9a-zA-Z]+)", magnet)
    return m.group(1) if m else "magnet"


def _destino_ds(nombre, categoria):
    serie = es_serie(nombre, categoria)
    if not categoria and not serie:
        serie = None          # sin datos: carpeta por defecto
    return synology.destino_para(serie)


def guardar_torrent(data, nombre, categoria=None):
    """Entrega un .torrent al cliente configurado. Devuelve el texto para el usuario."""
    titulo = nombre[:-8] if nombre.lower().endswith(".torrent") else nombre
    nombre = nombre_torrent(nombre)
    ds = synology.cliente()
    if ds:
        destino = _destino_ds(titulo, categoria)
        ids = ds.añadir_torrent(data, nombre, destino)
        if C.DS_AVISAR:
            seguimiento.global_().añadir(seguimiento.chat_actual.get(), ids, titulo)
        return f"🧲 {titulo} → Download Station" + (f" ({destino})" if destino else "")
    if C.QBIT_URL:
        qbit_añadir(data=data, nombre=nombre)
        return f"🧲 {titulo} → qBittorrent"
    destino = ruta_libre(C.RUTA, nombre)
    with open(destino, "wb") as f:
        f.write(data)
    return f"🧲 {os.path.basename(destino)}"


def guardar_magnet(magnet, categoria=None):
    nombre = nombre_magnet(magnet)
    ds = synology.cliente()
    if ds:
        destino = _destino_ds(nombre, categoria)
        ids = ds.añadir_url(magnet, destino)
        if C.DS_AVISAR:
            seguimiento.global_().añadir(seguimiento.chat_actual.get(), ids, nombre)
        return f"🧲 {nombre} → Download Station" + (f" ({destino})" if destino else "")
    if C.QBIT_URL:
        qbit_añadir(magnet=magnet)
        return f"🧲 {nombre} → qBittorrent"
    if not C.GUARDAR_MAGNET:
        raise Aviso("Es un magnet y no hay ningún cliente por API configurado "
                    "(<code>ds_url</code> o <code>qbit_url</code>).")
    destino = ruta_libre(C.RUTA, limpiar(nombre) + ".magnet")
    with open(destino, "w") as f:
        f.write(magnet)
    return (f"🧲 {os.path.basename(destino)} (guardado como .magnet: Download Station no lo lee "
            f"desde la carpeta vigilada; configura ds_url)")


# ---- Archivos directos ---------------------------------------------------------
def comprobar_espacio(carpeta, necesario):
    """Lanza Aviso si el archivo no cabe (o supera el límite configurado)."""
    if necesario and C.MAX_DESCARGA_GB and necesario > C.MAX_DESCARGA_GB * 1024 ** 3:
        raise Aviso(f"El archivo ocupa {tam(necesario)} y el límite es {C.MAX_DESCARGA_GB} GiB "
                    f"(<code>max_descarga_gb</code>).")
    os.makedirs(carpeta, exist_ok=True)
    libre = shutil.disk_usage(carpeta).free
    if necesario and necesario > libre - C.MARGEN_DISCO_GB * 1024 ** 3:
        raise Aviso(f"No hay espacio: el archivo ocupa {tam(necesario)} y quedan {tam(libre)} libres.")
    return libre


def descargar_archivo(url, referer=None, r=None, primero=b""):
    """Descarga directa de cualquier archivo a RUTA_ARCHIVOS (reutiliza la respuesta si ya está abierta)."""
    if r is None:
        r = abrir(sesion(), url, referer)
    try:
        total_esperado = int(r.headers.get("Content-Length") or 0)
        libre = comprobar_espacio(C.RUTA_ARCHIVOS, total_esperado)
        limite = C.MAX_DESCARGA_GB * 1024 ** 3 if C.MAX_DESCARGA_GB else float("inf")
        limite = min(limite, libre - C.MARGEN_DISCO_GB * 1024 ** 3)
        destino = ruta_libre(C.RUTA_ARCHIVOS, nombre_de_respuesta(r, r.url_final))
        parcial = destino + ".part"
        total = 0
        try:
            with open(parcial, "wb") as f:
                if primero:
                    f.write(primero)
                    total += len(primero)
                for chunk in r.iter_content(1024 * 1024):
                    f.write(chunk)
                    total += len(chunk)
                    if total > limite:
                        raise Aviso("Descarga cancelada: supera el límite de tamaño o el espacio libre.")
            os.replace(parcial, destino)
        except BaseException:
            try:
                os.remove(parcial)
            except OSError:
                pass
            raise
    finally:
        r.close()
    return f"📁 {os.path.basename(destino)} ({tam(total)})"
