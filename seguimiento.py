"""
Seguimiento de las tareas que el bot crea en Download Station, para avisar al terminar.
Se guarda en un JSON en la carpeta de configuración, así sobrevive a los reinicios.
"""

import contextvars
import json
import logging
import os
import threading
import time

import config as C
from utilidades import tam

log = logging.getLogger("bot.seguimiento")

# Chat de Telegram que ha pedido la descarga en curso (lo fija el bot antes de cada acción).
chat_actual = contextvars.ContextVar("chat_actual", default=None)

CADUCIDAD = 14 * 24 * 3600   # se deja de seguir una tarea a las dos semanas


class Seguimiento:
    def __init__(self, ruta):
        self.ruta = ruta
        self._lock = threading.Lock()
        self.pendientes = []
        try:
            with open(ruta, encoding="utf-8") as f:
                self.pendientes = json.load(f)
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("No se pudo leer %s (%s); empiezo de cero", ruta, e)

    def _guardar(self):
        try:
            os.makedirs(os.path.dirname(self.ruta), exist_ok=True)
            tmp = self.ruta + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.pendientes, f, ensure_ascii=False)
            os.replace(tmp, self.ruta)
        except OSError as e:
            log.warning("No se pudo guardar el seguimiento (%s)", e)

    def añadir(self, chat_id, ids, titulo):
        if chat_id is None:
            return
        with self._lock:
            self.pendientes.append({"chat": chat_id, "ids": list(ids or []), "titulo": titulo,
                                    "desde": time.time()})
            self._guardar()

    def revisar(self, tareas, ahora=None):
        """
        Compara con la lista de tareas de Download Station.
        Devuelve [(chat_id, texto)] con los avisos que hay que mandar.
        """
        ahora = ahora or time.time()
        por_id = {t["id"]: t for t in tareas}
        por_titulo = {t["titulo"]: t for t in tareas}
        avisos, quedan = [], []
        with self._lock:
            for p in self.pendientes:
                encontradas = [por_id[i] for i in p["ids"] if i in por_id]
                if not encontradas and p["titulo"] in por_titulo:
                    encontradas = [por_titulo[p["titulo"]]]
                    p["ids"] = [encontradas[0]["id"]]      # a partir de ahora, por id
                estados = {t["estado"] for t in encontradas}
                if encontradas and estados <= TERMINADO_O_ERROR:
                    if "error" in estados:
                        avisos.append((p["chat"], f"⚠️ Download Station marca con error: {p['titulo']}"))
                    else:
                        total = sum(t["tamaño"] for t in encontradas)
                        avisos.append((p["chat"], f"✅ Descarga terminada: {p['titulo']} ({tam(total)})"))
                    continue
                if ahora - p["desde"] > CADUCIDAD:
                    continue
                quedan.append(p)
            if avisos or len(quedan) != len(self.pendientes):
                self.pendientes = quedan
                self._guardar()
            else:
                self.pendientes = quedan
        return avisos


TERMINADO_O_ERROR = {"finished", "seeding", "error"}

_seguimiento = None


def global_():
    global _seguimiento
    if _seguimiento is None:
        _seguimiento = Seguimiento(os.path.join(C.RUTA_CONFIG, "seguimiento.json"))
    return _seguimiento
