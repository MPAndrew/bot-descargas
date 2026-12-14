"""Peticiones HTTP: cabeceras, cookies acotadas por dominio y redirecciones a mano."""

import re
from urllib.parse import urljoin, urlparse

import requests

import config as C
from utilidades import Aviso, limpiar


class RedireccionMagnet(Exception):
    def __init__(self, magnet):
        super().__init__("magnet")
        self.magnet = magnet


def _coincide(h, dominio):
    dominio = C.host(dominio) if "://" in dominio else dominio.lower()
    return bool(dominio) and (h == dominio or h.endswith("." + dominio))


def es_tracker(url):
    """True si la URL pertenece a uno de los trackers configurados en tracker_url."""
    h = C.host(url)
    return bool(h) and any(_coincide(h, t) for t in C.TRACKERS)


def admite_cookies(url):
    h = C.host(url)
    return bool(h) and (es_tracker(url) or any(_coincide(h, d) for d in C.COOKIES_DOMINIOS))


def base_de(url):
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def sesion():
    s = requests.Session()
    s.headers["User-Agent"] = C.USER_AGENT
    return s


def abrir(s, url, referer=None):
    """
    GET siguiendo redirecciones a mano: así se cazan las redirecciones a magnet:
    y se decide en cada salto si se envían las cookies (solo a dominios de confianza).
    """
    for _ in range(10):
        if urlparse(url).scheme not in ("http", "https"):
            raise Aviso("Solo se admiten enlaces http(s).")
        headers = {}
        if referer:
            headers["Referer"] = referer
        if C.COOKIES and admite_cookies(url):
            headers["Cookie"] = C.COOKIES
        r = s.get(url, headers=headers, timeout=C.TIMEOUT, stream=True, allow_redirects=False)
        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("Location", "")
            r.close()
            if loc.startswith("magnet:"):
                raise RedireccionMagnet(loc)
            url = urljoin(url, loc)
            continue
        if r.status_code >= 400:
            r.close()
            r.raise_for_status()
        r.url_final = url
        return r
    raise Aviso("Demasiadas redirecciones.")


def leer(r, limite=None):
    limite = limite or C.MAX_TORRENT_BYTES
    partes, total = [], 0
    try:
        for chunk in r.iter_content(64 * 1024):
            partes.append(chunk)
            total += len(chunk)
            if total > limite:
                break
    finally:
        r.close()
    return b"".join(partes)


def nombre_de_respuesta(r, url):
    cd = r.headers.get("Content-Disposition", "")
    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I) or \
        re.search(r'filename="?([^";]+)"?', cd, re.I)
    return limpiar(m.group(1) if m else urlparse(url).path)
