"""Configuración del bot: todo sale de variables de entorno."""

from os import environ
from urllib.parse import urlparse


def _texto(nombre, defecto=""):
    # Una variable vacía cuenta como no definida (Portainer y compose pasan "" a menudo)
    return environ.get(nombre, "").strip() or defecto


def _si(nombre, defecto):
    return _texto(nombre, defecto).lower() in ("si", "sí", "yes", "true", "1")


def _entero(nombre, defecto):
    try:
        return int(_texto(nombre, str(defecto)))
    except ValueError:
        return defecto


def _lista(nombre):
    return [x.strip() for x in _texto(nombre).split(",") if x.strip()]


def leer_ids(prefijo):
    ids, i = [], 1
    while environ.get(f"{prefijo}{i}"):
        ids.append(int(environ[f"{prefijo}{i}"]))
        i += 1
    return ids


# ---- Telegram ---------------------------------------------------------------
TOKEN = _texto("token")
USUARIOS = set(leer_ids("usuario"))
GRUPOS = set(leer_ids("grupo"))
PERMITIDOS = USUARIOS | GRUPOS

# ---- Carpetas ---------------------------------------------------------------
RUTA = _texto("ruta", "/home/descargas")                  # carpeta vigilada de torrents
RUTA_ARCHIVOS = _texto("ruta_archivos", "/home/archivos")  # vídeos y archivos directos
RUTA_CONFIG = _texto("ruta_config", "/config")             # registro y estado persistente
PUID = _entero("PUID", -1)
PGID = _entero("PGID", -1)

# ---- Tracker UNIT3D (HD-Olimpo...) -------------------------------------------
# Las claves (api_token, rsskey) y las cookies SOLO se envían a estos dominios.
TRACKERS = [u.rstrip("/") for u in _lista("tracker_url")]
TRACKER = TRACKERS[0] if TRACKERS else ""
RSSKEY = _texto("rsskey")
API_TOKEN = _texto("api_token")
COOKIES = _texto("cookies")
COOKIES_DOMINIOS = _lista("cookies_dominios")   # dominios extra que reciben las cookies

USER_AGENT = _texto("user_agent",
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# ---- Clientes torrent -------------------------------------------------------
GUARDAR_MAGNET = _si("guardar_magnet", "si")

QBIT_URL = _texto("qbit_url").rstrip("/")
QBIT_USER = _texto("qbit_user")
QBIT_PASS = _texto("qbit_pass")

DS_URL = _texto("ds_url").rstrip("/")             # p. ej. http://192.168.1.10:5000
DS_USER = _texto("ds_user")
DS_PASS = _texto("ds_pass")
DS_VERIFICAR_SSL = _si("ds_verificar_ssl", "si")
DS_DESTINO = _texto("ds_destino").strip("/")      # carpeta compartida, p. ej. video/Descargas
DS_DESTINO_PELICULAS = _texto("ds_destino_peliculas").strip("/")
DS_DESTINO_SERIES = _texto("ds_destino_series").strip("/")
DS_AVISAR = _si("ds_avisar", "si")                # avisar cuando termina una descarga
DS_INTERVALO = max(60, _entero("ds_intervalo", 300))

# ---- Alertas (/avisar) -------------------------------------------------------
AVISOS_INTERVALO = max(600, _entero("avisos_intervalo", 1800))   # segundos; mínimo 10 min
CADUCIDAD_BOTONES_AVISO = 7 * 24 * 3600                          # botones de un aviso: 7 días

# ---- Límites ----------------------------------------------------------------
MAX_TORRENT_BYTES = 10 * 1024 * 1024
MAX_CANDIDATOS = 15
MAX_RESULTADOS = 20
TIMEOUT = 30
MAX_DESCARGA_GB = _entero("max_descarga_gb", 50)  # 0 = sin límite
MARGEN_DISCO_GB = 2                                # espacio que se deja libre siempre
CADUCIDAD_BOTONES = 3600                           # segundos


def secretos():
    """Valores que nunca deben aparecer en registros ni mensajes."""
    vals = [TOKEN, RSSKEY, API_TOKEN, COOKIES, QBIT_PASS, DS_PASS]
    # cada cookie por separado, por si aparece solo su valor
    for parte in COOKIES.split(";"):
        if "=" in parte:
            vals.append(parte.split("=", 1)[1].strip())
    return [v for v in vals if v and len(v) >= 6]


def host(url):
    return (urlparse(url).hostname or "").lower()
