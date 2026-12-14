"""
Alertas: «avísame cuando aparezca X en el tracker».

Cada alerta guarda los torrents que ya existían al crearla, así solo se avisa de los nuevos.
Se guardan en un JSON en la carpeta de configuración y sobreviven a los reinicios.
"""

import json
import logging
import os
import re
import threading
import time
import uuid

import config as C

log = logging.getLogger("bot.avisos")

MAX_POR_CHAT = 20
_FREE = re.compile(r"\b(free|freeleech)\b", re.I)


def interpretar(texto):
    """'Dune 2160p free' → ('Dune 2160p', True): la palabra free pide solo freeleech."""
    solo_free = bool(_FREE.search(texto or ""))
    busqueda = " ".join(_FREE.sub(" ", texto or "").split())
    return busqueda, solo_free


def ya_vistos(ops, solo_free):
    """Torrents que ya existen al crear la alerta y por los que no hay que avisar."""
    return [o["id"] for o in ops if not solo_free or o.get("free", 0) >= 100]


def descripcion(a):
    return a["busqueda"] + (" (solo freeleech)" if a.get("solo_free") else "")


class Avisos:
    def __init__(self, ruta):
        self.ruta = ruta
        self._lock = threading.Lock()
        self.lista = []
        try:
            with open(ruta, encoding="utf-8") as f:
                self.lista = json.load(f)
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("No se pudo leer %s (%s); empiezo de cero", ruta, e)

    def _guardar(self):
        try:
            os.makedirs(os.path.dirname(self.ruta), exist_ok=True)
            tmp = self.ruta + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.lista, f, ensure_ascii=False)
            os.replace(tmp, self.ruta)
        except OSError as e:
            log.warning("No se pudieron guardar los avisos (%s)", e)

    def de_chat(self, chat):
        return [a for a in self.lista if a["chat"] == chat]

    def añadir(self, chat, busqueda, solo_free, vistos):
        with self._lock:
            if len(self.de_chat(chat)) >= MAX_POR_CHAT:
                return None
            for a in self.de_chat(chat):     # la misma alerta dos veces: se reutiliza
                if a["busqueda"].lower() == busqueda.lower() and a["solo_free"] == solo_free:
                    return a
            a = {"id": uuid.uuid4().hex[:8], "chat": chat, "busqueda": busqueda,
                 "solo_free": solo_free, "vistos": sorted(set(vistos)), "desde": time.time()}
            self.lista.append(a)
            self._guardar()
            return a

    def borrar(self, chat, id_):
        with self._lock:
            antes = len(self.lista)
            self.lista = [a for a in self.lista if not (a["chat"] == chat and a["id"] == id_)]
            if len(self.lista) != antes:
                self._guardar()
                return True
            return False

    def revisar(self, buscar):
        """
        buscar(busqueda) → lista de opciones del tracker (con 'id' y 'free').
        Devuelve [(alerta, [opciones nuevas])] y marca las nuevas como vistas.
        """
        resultados = []
        for a in list(self.lista):
            try:
                ops = buscar(a["busqueda"])
            except Exception as e:
                log.warning("No se pudo revisar el aviso «%s»: %s", a["busqueda"], e)
                continue
            vistos = set(a["vistos"])
            # con «solo freeleech», un torrent que aún no es free no se marca como visto:
            # si más tarde lo ponen en freeleech, también se avisa
            nuevas = [o for o in ops if o["id"] not in vistos and
                      (not a.get("solo_free") or o.get("free", 0) >= 100)]
            if not nuevas:
                continue
            with self._lock:
                a["vistos"] = sorted(vistos | {o["id"] for o in nuevas})
                self._guardar()
            resultados.append((a, nuevas))
        return resultados


_avisos = None


def global_():
    global _avisos
    if _avisos is None:
        _avisos = Avisos(os.path.join(C.RUTA_CONFIG, "avisos.json"))
    return _avisos
