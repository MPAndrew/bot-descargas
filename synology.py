"""
Cliente mínimo de la API web de Synology Download Station.

- Las tareas se crean con SYNO.DownloadStation2.Task (la que usa DSM 7; no está
  documentada por Synology, pero es la que usan Sonarr, Radarr y la propia web).
  Si no existe (DSM 6), se usa SYNO.DownloadStation.Task v1, que sí está documentada.
- El listado de tareas usa SYNO.DownloadStation.Task v1 (estados en texto).
"""

import json
import logging
import threading

import requests

import config as C
from utilidades import Aviso

log = logging.getLogger("bot.ds")

ERRORES = {
    100: "error desconocido", 101: "parámetro no válido", 102: "la API no existe",
    103: "el método no existe", 104: "versión no admitida", 105: "el usuario no tiene permiso",
    106: "la sesión ha caducado", 107: "sesión cerrada por otro inicio de sesión",
    119: "sesión no válida",
}
ERRORES_LOGIN = {
    400: "usuario o contraseña incorrectos", 401: "la cuenta está desactivada",
    402: "permiso denegado", 403: "la cuenta tiene verificación en dos pasos (usa un usuario sin 2FA)",
    404: "falló la verificación en dos pasos", 407: "IP bloqueada por demasiados intentos",
}
ERRORES_TAREA = {
    400: "falló la subida del archivo", 401: "se ha alcanzado el máximo de tareas",
    402: "no hay permiso sobre la carpeta de destino", 403: "la carpeta de destino no existe",
    404: "tarea no válida", 406: "no hay carpeta de destino por defecto en Download Station",
    407: "no se pudo fijar la carpeta de destino", 408: "el archivo no existe",
    409: "la tarea ya existe en Download Station", 410: "la tarea ya ha terminado",
}
_SESION_CADUCADA = {105, 106, 107, 119}

# Estados de SYNO.DownloadStation2 (numéricos) traducidos a los de la v1 (texto)
ESTADOS_NUM = {1: "waiting", 2: "downloading", 3: "paused", 4: "finishing", 5: "finished",
               6: "hash_checking", 7: "seeding", 8: "seeding", 9: "filehosting_waiting",
               10: "extracting", 11: "error"}
ESTADOS_ES = {"waiting": "⏳ en cola", "downloading": "⬇️ descargando", "paused": "⏸ pausada",
              "finishing": "⏳ terminando", "finished": "✅ terminada", "hash_checking": "🔍 comprobando",
              "seeding": "🌱 compartiendo", "filehosting_waiting": "⏳ esperando",
              "extracting": "📦 descomprimiendo", "error": "⚠️ error"}
TERMINADO = {"finished", "seeding"}


class ErrorDS(Aviso):
    def __init__(self, codigo, tabla=None):
        self.codigo = codigo
        texto = (tabla or {}).get(codigo) or ERRORES.get(codigo) or f"código {codigo}"
        super().__init__(f"Download Station: {texto}.")


def estado(t):
    s = t.get("status")
    if isinstance(s, int) or (isinstance(s, str) and s.isdigit()):
        s = ESTADOS_NUM.get(int(s), "error" if int(s) >= 100 else "waiting")
    return s or "waiting"


class DownloadStation:
    def __init__(self, url, usuario, clave, verificar_ssl=True):
        self.url = url.rstrip("/")
        self.usuario = usuario
        self.clave = clave
        self.s = requests.Session()
        self.s.verify = verificar_ssl
        self.sid = None
        self.apis = None
        self._lock = threading.Lock()

    # ---- bajo nivel ----------------------------------------------------------
    def _consultar_apis(self):
        r = self.s.get(f"{self.url}/webapi/query.cgi", timeout=C.TIMEOUT,
                       params={"api": "SYNO.API.Info", "version": 1, "method": "query",
                               "query": "SYNO.API.Auth,SYNO.DownloadStation.Task,"
                                        "SYNO.DownloadStation2.Task"})
        r.raise_for_status()
        d = r.json()
        if not d.get("success"):
            raise ErrorDS(d.get("error", {}).get("code", 100))
        self.apis = d["data"]
        if "SYNO.DownloadStation.Task" not in self.apis and "SYNO.DownloadStation2.Task" not in self.apis:
            raise Aviso("Download Station no está instalado o no responde en ds_url.")

    def _api(self, nombre):
        if self.apis is None:
            self._consultar_apis()
        a = self.apis.get(nombre)
        if not a:
            return None
        maximo = int(a.get("maxVersion", 1))
        version = 2 if nombre == "SYNO.DownloadStation2.Task" else min(maximo, 3)
        return f"{self.url}/webapi/{a['path']}", version

    def _login(self):
        ruta, _ = self._api("SYNO.API.Auth")
        version = min(int(self.apis["SYNO.API.Auth"].get("maxVersion", 2)), 6)
        r = self.s.get(ruta, timeout=C.TIMEOUT,
                       params={"api": "SYNO.API.Auth", "version": version, "method": "login",
                               "account": self.usuario, "passwd": self.clave,
                               "session": "DownloadStation", "format": "sid"})
        r.raise_for_status()
        d = r.json()
        if not d.get("success"):
            raise ErrorDS(d.get("error", {}).get("code", 100), ERRORES_LOGIN)
        self.sid = d["data"]["sid"]

    def _llamar(self, api, metodo, params=None, archivos=None, post=False, errores=None):
        """Llama a la API; si la sesión ha caducado, vuelve a entrar una vez."""
        with self._lock:
            for intento in (1, 2):
                if not self.sid:
                    self._login()
                ruta, version = self._api(api)
                p = {"api": api, "version": version, "method": metodo, "_sid": self.sid}
                p.update(params or {})
                if post or archivos:
                    r = self.s.post(ruta, data=p, files=archivos, timeout=C.TIMEOUT)
                else:
                    r = self.s.get(ruta, params=p, timeout=C.TIMEOUT)
                r.raise_for_status()
                d = r.json()
                if d.get("success"):
                    return d.get("data") or {}
                codigo = d.get("error", {}).get("code", 100)
                if codigo in _SESION_CADUCADA and intento == 1:
                    self.sid = None
                    continue
                raise ErrorDS(codigo, errores)

    def disponible(self, api):
        if self.apis is None:
            self._consultar_apis()
        return api in self.apis

    # ---- tareas --------------------------------------------------------------
    @staticmethod
    def _ids(data):
        ids = data.get("task_id") or data.get("task_ids") or []
        return [ids] if isinstance(ids, str) else list(ids)

    def añadir_torrent(self, data, nombre, destino=""):
        """Crea una tarea a partir del contenido de un .torrent. Devuelve los id creados."""
        if self.disponible("SYNO.DownloadStation2.Task"):
            # En la v2 los parámetros van codificados en JSON y el archivo se cita por su nombre de campo.
            params = {"type": json.dumps("file"), "file": json.dumps(["torrent"]),
                      "create_list": "false"}
            if destino:
                params["destination"] = json.dumps(destino)
            archivos = {"torrent": (nombre, data, "application/x-bittorrent")}
            return self._ids(self._llamar("SYNO.DownloadStation2.Task", "create", params,
                                          archivos=archivos, errores=ERRORES_TAREA))
        params = {"destination": destino} if destino else {}
        archivos = {"file": (nombre, data, "application/x-bittorrent")}
        return self._ids(self._llamar("SYNO.DownloadStation.Task", "create", params,
                                      archivos=archivos, errores=ERRORES_TAREA))

    def añadir_url(self, url, destino=""):
        """Crea una tarea a partir de un magnet o una URL."""
        if self.disponible("SYNO.DownloadStation2.Task"):
            params = {"type": "url", "url": url, "create_list": "false"}
            if destino:
                params["destination"] = destino
            return self._ids(self._llamar("SYNO.DownloadStation2.Task", "create", params,
                                          errores=ERRORES_TAREA))
        params = {"uri": url}
        if destino:
            params["destination"] = destino
        return self._ids(self._llamar("SYNO.DownloadStation.Task", "create", params,
                                      post=True, errores=ERRORES_TAREA))

    def tareas(self):
        """Lista de tareas: [{id, titulo, tamaño, bajado, velocidad, estado}]."""
        d = self._llamar("SYNO.DownloadStation.Task", "list",
                         {"additional": "transfer", "offset": 0, "limit": -1})
        res = []
        for t in d.get("tasks", []):
            tr = (t.get("additional") or {}).get("transfer") or {}
            res.append({"id": t.get("id"), "titulo": t.get("title") or "?",
                        "tamaño": int(t.get("size") or 0),
                        "bajado": int(tr.get("size_downloaded") or 0),
                        "velocidad": int(tr.get("speed_download") or 0),
                        "estado": estado(t)})
        return res


_cliente = None


def cliente():
    """Cliente compartido, o None si Download Station no está configurado."""
    global _cliente
    if not (C.DS_URL and C.DS_USER):
        return None
    if _cliente is None:
        _cliente = DownloadStation(C.DS_URL, C.DS_USER, C.DS_PASS, C.DS_VERIFICAR_SSL)
    return _cliente


def destino_para(serie):
    if serie and C.DS_DESTINO_SERIES:
        return C.DS_DESTINO_SERIES
    if serie is False and C.DS_DESTINO_PELICULAS:
        return C.DS_DESTINO_PELICULAS
    return C.DS_DESTINO
