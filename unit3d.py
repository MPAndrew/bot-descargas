"""
Integración con trackers UNIT3D (HD-Olimpo y similares) a través de su API.

La API solo se usa contra los dominios de `tracker_url`: el api_token y la rsskey
nunca se envían a otras webs aunque el enlace tenga la misma forma.
"""

import logging
import re
from urllib.parse import urlparse

import requests

import config as C
from destinos import guardar_torrent
from red import abrir, es_tracker, leer, sesion
from utilidades import Aviso, info_torrent, orden_calidad, tam

log = logging.getLogger("bot.unit3d")


def api(base):
    if not es_tracker(base):
        raise Aviso("Ese dominio no está en <code>tracker_url</code>: no le envío tus claves.")
    s = sesion()
    s.headers["Authorization"] = f"Bearer {C.API_TOKEN}"
    s.headers["Accept"] = "application/json"
    return s


def _get(base, ruta, params=None):
    params = dict(params or {})
    params["api_token"] = C.API_TOKEN       # algunos UNIT3D solo leen el token en la query
    r = api(base).get(f"{base}{ruta}", params=params, timeout=C.TIMEOUT)
    if r.status_code in (401, 403):
        raise Aviso("El tracker ha rechazado el <code>api_token</code> (¿caducado o revocado?).")
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        raise Aviso("El tracker no ha devuelto JSON: revisa <code>tracker_url</code>.")


def atributos(d):
    return d.get("attributes") or (d.get("data") or {}).get("attributes") or d


def enlace_descarga(base, tid, a):
    link = a.get("download_link")
    if link and es_tracker(link):
        return link
    if C.RSSKEY and tid:
        return f"{base}/torrent/download/{tid}.{C.RSSKEY}"
    return None


def poster_grande(url):
    return re.sub(r"/t/p/w\d+/", "/t/p/w500/", url or "") or None


def titulo_limpio(nombre):
    return re.split(r"\s*\[", nombre or "", maxsplit=1)[0].strip() or nombre


def _num(v):
    """'100%', 100, '0' → int; lo que no se entienda → 0."""
    if isinstance(v, bool):
        return 100 if v else 0
    m = re.search(r"\d+", str(v or ""))
    return int(m.group()) if m else 0


def _si(v):
    return v is True or str(v).lower() in ("1", "true", "yes", "si", "sí")


def marcas(a):
    """Freeleech, doble subida y extras (DV/HDR/Atmos) de un torrent."""
    res = []
    free = _num(a.get("freeleech", a.get("free", 0)))
    if free >= 100:
        res.append("🆓")
    elif free > 0:
        res.append(f"🆓{free}%")
    if _si(a.get("double_upload", a.get("doubleup"))):
        res.append("×2")
    if _si(a.get("internal")):
        res.append("🏠")
    nombre = (a.get("name") or "").lower()
    for patron, etq in ((r"\bdv\b|dolby.?vision", "DV"), (r"hdr", "HDR"),
                        (r"atmos", "Atmos"), (r"\bdcp\b", "DCP")):
        if re.search(patron, nombre):
            res.append(etq)
    return res


def opcion(base, t):
    """Convierte un torrent de la API en una opción con botón."""
    a = atributos(t)
    tid = t.get("id") or a.get("id")
    nombre = a.get("name") or str(tid or "?")
    link = enlace_descarga(base, tid, a)
    if not link:
        return None
    seeders = a.get("seeders")
    muerto = seeders is not None and _num(seeders) == 0
    res = a.get("resolution") or ""
    tipo = a.get("type") or ""
    partes = [f"{tipo} {res}".strip(), tam(a.get("size")) if a.get("size") else "",
              ("💀 0↑" if muerto else f"{seeders if seeders is not None else '?'}↑"),
              " ".join(marcas(a))]
    return {"tipo": "torrent_url", "url": link, "nombre": nombre, "id": str(tid or nombre),
            "free": _num(a.get("freeleech", a.get("free", 0))),
            "categoria": a.get("category") or "", "categoria_id": a.get("category_id"),
            "base": " · ".join(p for p in partes if p),
            "titulo": titulo_limpio(nombre), "uploader": a.get("uploader") or "",
            "orden": (muerto, orden_calidad(res + " " + nombre), -_num(seeders), -_num(a.get("size"))),
            "tmdb": a.get("tmdb_id"), "attrs": a}


def etiquetar(ops, con_titulo):
    """Texto del botón: con el título si hay varios títulos distintos; si no, con el uploader."""
    for o in ops:
        if con_titulo:       # el título delante (recortado) para que no lo corte el límite de 64
            t = o["titulo"] if len(o["titulo"]) <= 28 else o["titulo"][:27] + "…"
            o["etiqueta"] = f"{t} · {o['base']}"
        else:
            o["etiqueta"] = o["base"] + (f" · {o['uploader']}" if o["uploader"] else "")
    return ops


def ficha_de(a, url=None):
    meta = a.get("meta") or {}
    f = {"poster": poster_grande(meta.get("poster")),
         "titulo": titulo_limpio(a.get("name") or ""),
         "tipo": a.get("category") or ""}
    if url:
        f["enlace"] = url
    return f


# ---- Ficha de un torrent ---------------------------------------------------------
def descargar(op):
    """Baja el .torrent de una opción y lo entrega al cliente."""
    data = leer(abrir(sesion(), op["url"]))
    info = info_torrent(data)
    if not info:
        raise Aviso("La descarga no ha devuelto un .torrent válido (¿rsskey correcta?).")
    return guardar_torrent(data, info[0] or op["nombre"], op.get("categoria"))


def ficha_torrent(base, tid, url):
    """Consulta un torrent por la API. Devuelve (opción para descargarlo, ficha). No descarga nada."""
    a = atributos(_get(base, f"/api/torrents/{tid}"))
    link = enlace_descarga(base, tid, a)
    if not link:
        raise Aviso("La API no da enlace de descarga para ese torrent (configura <code>rsskey</code>).")
    tipo = " - ".join(x for x in (a.get("category"), a.get("resolution"), a.get("type"),
                                  tam(a.get("size")) if a.get("size") else None) if x)
    m = marcas(a)
    ficha = {"poster": poster_grande((a.get("meta") or {}).get("poster")),
             "titulo": a.get("name") or tid, "uploader": a.get("uploader"),
             "tipo": tipo + (f" {' '.join(m)}" if m else ""), "enlace": url}
    op = {"tipo": "torrent_url", "url": link, "nombre": a.get("name") or tid, "categoria": a.get("category")}
    return op, ficha


# ---- Búsquedas -------------------------------------------------------------------
def filtrar(base, params, categoria=None):
    """Consulta /api/torrents/filter y devuelve (opciones ordenadas, ficha o None)."""
    params = dict(params)
    params.setdefault("perPage", 100)
    d = _get(base, "/api/torrents/filter", params)
    ops = [o for o in (opcion(base, t) for t in d.get("data", []) or []) if o]
    if categoria is not None:
        ops = [o for o in ops if o["categoria_id"] is None or str(o["categoria_id"]) == str(categoria)]
    ops.sort(key=lambda o: o["orden"])
    ficha = None
    if ops and len({(o["tmdb"], o["categoria"]) for o in ops}) == 1 and ops[0]["tmdb"]:
        ficha = ficha_de(ops[0]["attrs"])       # todas son versiones del mismo título
    for o in ops:
        o.pop("attrs", None)
    return etiquetar(ops, con_titulo=ficha is None), ficha


def similares(base, cat, tmdb, url):
    ops, ficha = filtrar(base, {"tmdbId": tmdb, "categories[]": cat}, categoria=cat)
    if ficha:
        ficha["enlace"] = url
    return ops[:C.MAX_RESULTADOS], ficha


_RES_BUSQUEDA = {"2160p": "2160p", "4k": "2160p", "uhd": "2160p", "1080p": "1080p", "720p": "720p"}


def interpretar_busqueda(texto):
    """'The Bear S03E02 1080p' → ('The Bear', 3, 2, '1080p')."""
    t = " ".join((texto or "").split())
    temporada = episodio = None
    m = re.search(r"\bS(\d{1,2})(?:\s*E(\d{1,3}))?\b", t, re.I) or \
        re.search(r"\btemporada\s+(\d{1,2})\b", t, re.I)
    if m:
        temporada = int(m.group(1))
        if m.lastindex and m.lastindex >= 2 and m.group(2):
            episodio = int(m.group(2))
        t = (t[:m.start()] + t[m.end():]).strip()
    res = None
    for palabra in re.findall(r"\b(2160p|4k|uhd|1080p|720p)\b", t, re.I):
        res = _RES_BUSQUEDA[palabra.lower()]
    t = re.sub(r"\b(2160p|4k|uhd|1080p|720p)\b", "", t, flags=re.I)
    return " ".join(t.split()), temporada, episodio, res


def buscar(texto, base=None):
    """Busca por nombre. Devuelve (opciones, ficha, descripción de la búsqueda)."""
    ops, ficha, descripcion = buscar_todo(texto, base)
    return ops[:C.MAX_RESULTADOS], ficha, descripcion


def buscar_todo(texto, base=None, recientes=False):
    """
    Como buscar(), pero sin recortar los resultados.
    Con recientes=True pide primero los más nuevos (para las alertas), por si hay más de 100.
    """
    base = base or C.TRACKER
    if not base or not C.API_TOKEN:
        raise Aviso("Para buscar hace falta configurar <code>tracker_url</code> y <code>api_token</code>.")
    nombre, temporada, episodio, res = interpretar_busqueda(texto)
    if len(nombre) < 2:
        raise Aviso("Escribe al menos el título: <code>/buscar Dune 2160p</code>")
    params = {"name": nombre}
    if temporada is not None:
        params["seasonNumber"] = temporada
    if episodio is not None:
        params["episodeNumber"] = episodio
    if recientes:
        try:
            ops, ficha = filtrar(base, dict(params, sortField="created_at", sortDirection="desc"))
        except requests.HTTPError:          # este UNIT3D no admite ese orden: sin él
            ops, ficha = filtrar(base, params)
    else:
        ops, ficha = filtrar(base, params)
    if res:
        ops = [o for o in ops if orden_calidad(o["base"] + " " + o["nombre"]) == orden_calidad(res)]
    descripcion = " ".join(x for x in (nombre, f"S{temporada:02d}" if temporada is not None else "",
                                       f"E{episodio:02d}" if episodio is not None else "", res or "") if x)
    return ops, ficha, descripcion


def por_id_externo(imdb=None, tmdb=None, base=None):
    base = base or C.TRACKER
    if not base or not C.API_TOKEN:
        raise Aviso("Para buscar por IMDb/TMDB hace falta <code>tracker_url</code> y <code>api_token</code>.")
    params = {"imdbId": int(imdb)} if imdb else {"tmdbId": int(tmdb)}
    ops, ficha = filtrar(base, params)
    return ops[:C.MAX_RESULTADOS], ficha


# ---- Perfil ------------------------------------------------------------------------
def _cifra(v, bytes_=False):
    """Los UNIT3D devuelven unas veces números y otras texto ya formateado ('1.2 TiB')."""
    if v is None or v == "":
        return "?"
    if bytes_ and (isinstance(v, (int, float)) or str(v).isdigit()):
        return tam(v)
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def perfil(base=None):
    """Datos de tu cuenta: {usuario, grupo, subido, bajado, ratio, buffer, seeding, leeching, bonus, hnr}."""
    base = base or C.TRACKER
    if not base or not C.API_TOKEN:
        raise Aviso("Para ver el perfil hace falta <code>tracker_url</code> y <code>api_token</code>.")
    a = atributos(_get(base, "/api/user"))
    grupo = a.get("group")
    if isinstance(grupo, dict):
        grupo = grupo.get("name")
    hnr = a.get("hit_and_runs", a.get("hitandruns", a.get("hnr")))
    return {"usuario": a.get("username") or "?", "grupo": grupo or "",
            "subido": _cifra(a.get("uploaded"), True), "bajado": _cifra(a.get("downloaded"), True),
            "ratio": _cifra(a.get("ratio")), "buffer": _cifra(a.get("buffer"), True),
            "seeding": _cifra(a.get("seeding")), "leeching": _cifra(a.get("leeching")),
            "bonus": _cifra(a.get("seedbonus", a.get("bonus"))),
            "hnr": None if hnr is None else _num(hnr)}


def ruta_unit3d(url):
    """Identifica las rutas de UNIT3D de una URL del tracker: ('similar', cat, tmdb) / ('torrent', id) / None."""
    if not es_tracker(url):
        return None
    p = urlparse(url).path
    m = re.search(r"/torrents/similar/(\d+)\.(\d+)", p)
    if m:
        return ("similar", m.group(1), m.group(2))
    m = re.search(r"/torrents?/(?:download/)?(\d+)", p)
    if m:
        return ("torrent", m.group(1))
    return None

