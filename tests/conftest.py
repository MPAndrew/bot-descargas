import json
import os
import sys
import types

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, "tests"))


# ---- python-telegram-bot falso, solo para poder importar bot.py en los tests ----------
def _stub_telegram():
    if "telegram" in sys.modules:
        return
    tg = types.ModuleType("telegram")
    const = types.ModuleType("telegram.constants")
    ext = types.ModuleType("telegram.ext")

    class _Cualquiera:
        def __init__(self, *a, **k):
            self.a, self.k = a, k

    for n in ("InlineKeyboardButton", "InlineKeyboardMarkup", "Update"):
        setattr(tg, n, type(n, (_Cualquiera,), {}))
    const.ParseMode = types.SimpleNamespace(HTML="HTML")
    const.ChatType = types.SimpleNamespace(PRIVATE="private")
    for n in ("Application", "CallbackQueryHandler", "CommandHandler", "MessageHandler"):
        setattr(ext, n, type(n, (_Cualquiera,), {}))
    ext.ContextTypes = types.SimpleNamespace(DEFAULT_TYPE=object)
    ext.filters = types.SimpleNamespace()
    sys.modules.update({"telegram": tg, "telegram.constants": const, "telegram.ext": ext})


_stub_telegram()


# ---- HTTP falso -------------------------------------------------------------------------
class Respuesta:
    def __init__(self, status=200, cuerpo=b"", headers=None, json_=None):
        self.status_code = status
        if json_ is not None:
            cuerpo = json.dumps(json_).encode()
            headers = {"Content-Type": "application/json", **(headers or {})}
        self.content = cuerpo if isinstance(cuerpo, bytes) else cuerpo.encode()
        self.headers = headers or {}
        self.encoding = "utf-8"
        self.cerrada = False

    @property
    def text(self):
        return self.content.decode()

    def json(self):
        return json.loads(self.content)

    def iter_content(self, n=1):
        # como requests con stream=True: cada llamada sigue donde se quedó la anterior
        self._pos = getattr(self, "_pos", 0)
        while self._pos < len(self.content):
            trozo = self.content[self._pos:self._pos + n]
            self._pos += len(trozo)
            yield trozo

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(response=self)

    def close(self):
        self.cerrada = True


class SesionFalsa:
    """Sustituye a requests.Session. `rutas` es una función (metodo, url, kw) → Respuesta."""
    rutas = None
    llamadas = []

    def __init__(self):
        self.headers = {}
        self.verify = True

    def _pedir(self, metodo, url, **kw):
        cabeceras = dict(self.headers)
        cabeceras.update(kw.get("headers") or {})
        SesionFalsa.llamadas.append({"metodo": metodo, "url": url, "headers": cabeceras, **kw})
        return SesionFalsa.rutas(metodo, url, kw)

    def get(self, url, **kw):
        return self._pedir("GET", url, **kw)

    def post(self, url, **kw):
        return self._pedir("POST", url, **kw)


@pytest.fixture
def http(monkeypatch):
    import requests
    SesionFalsa.llamadas = []
    SesionFalsa.rutas = lambda m, u, kw: Respuesta(404)
    monkeypatch.setattr(requests, "Session", SesionFalsa)
    return SesionFalsa


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    """Configuración limpia para cada test."""
    import config as C
    valores = {"TRACKERS": ["https://hd-olimpo.club"], "TRACKER": "https://hd-olimpo.club",
               "API_TOKEN": "TOKENAPI1234567890", "RSSKEY": "a" * 32, "COOKIES": "sesion=COOKIESECRETA",
               "COOKIES_DOMINIOS": [], "QBIT_URL": "", "DS_URL": "", "DS_USER": "", "DS_PASS": "",
               "DS_DESTINO": "", "DS_DESTINO_PELICULAS": "", "DS_DESTINO_SERIES": "",
               "DS_AVISAR": True, "GUARDAR_MAGNET": True, "TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
               "RUTA": str(tmp_path / "torrents"), "RUTA_ARCHIVOS": str(tmp_path / "archivos"),
               "RUTA_CONFIG": str(tmp_path / "config"), "MAX_DESCARGA_GB": 50, "MARGEN_DISCO_GB": 0}
    for k, v in valores.items():
        monkeypatch.setattr(C, k, v)
    import avisos
    import seguimiento
    import synology
    monkeypatch.setattr(synology, "_cliente", None)
    monkeypatch.setattr(seguimiento, "_seguimiento", None)
    monkeypatch.setattr(avisos, "_avisos", None)
    return C


def torrent_de_prueba(nombre=b"Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX", tam=58 * 1024 ** 3):
    return (b"d8:announce14:http://tracker4:infod6:lengthi" + str(tam).encode() + b"e4:name"
            + str(len(nombre)).encode() + b":" + nombre + b"12:piece lengthi262144e6:pieces0:ee")
