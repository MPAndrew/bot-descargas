"""Búsquedas y versiones en HD-Olimpo con respuestas simuladas de la API de UNIT3D."""

from urllib.parse import parse_qs, urlparse

from conftest import Respuesta, torrent_de_prueba


def t(id_, name, res, size, seeders, free="0%", double=False, tmdb=693134, cat="Películas"):
    return {"type": "torrent", "id": str(id_), "attributes": {
        "name": name, "category": cat, "category_id": 1, "type": "Full Disc" if "REMUX" not in name else "Remux",
        "resolution": res, "size": size, "seeders": seeders, "freeleech": free, "double_upload": double,
        "uploader": "uploader1", "tmdb_id": tmdb, "imdb_id": 15239678,
        "meta": {"poster": "https://image.tmdb.org/t/p/w92/abc.jpg"},
        "download_link": f"https://hd-olimpo.club/torrent/download/{id_}.{'a' * 32}"}}


DUNE = [t(1, "Dune Part Two 2024 1080p WEB-DL", "1080p", 8 * 1024 ** 3, 50),
        t(2, "Dune Part Two 2024 2160p UHD REMUX DV HDR Atmos", "2160p", 70 * 1024 ** 3, 12, free="100%"),
        t(3, "Dune Part Two 2024 2160p UHD BluRay", "2160p", 60 * 1024 ** 3, 0, double=True),
        t(4, "Dune Part Two 2024 720p", "720p", 4 * 1024 ** 3, 3, free="50%")]


def rutas_api(datos):
    def rutas(m, u, kw):
        if "/api/torrents/filter" in u:
            return Respuesta(json_={"data": datos})
        if "/torrent/download/" in u:
            return Respuesta(200, torrent_de_prueba(), {"Content-Type": "application/x-bittorrent"})
        return Respuesta(404)
    return rutas


def test_interpretar_busqueda():
    from unit3d import interpretar_busqueda
    assert interpretar_busqueda("The Bear S03E02 1080p") == ("The Bear", 3, 2, "1080p")
    assert interpretar_busqueda("Dune 4K") == ("Dune", None, None, "2160p")
    assert interpretar_busqueda("Fargo temporada 2") == ("Fargo", 2, None, None)


def test_buscar_ordena_marca_y_crea_ficha(cfg, http):
    import unit3d
    http.rutas = rutas_api(DUNE)
    ops, ficha, que = unit3d.buscar("Dune Part Two")
    llamada = http.llamadas[0]
    assert llamada["headers"]["Authorization"] == f"Bearer {cfg.API_TOKEN}"
    assert llamada["params"]["name"] == "Dune Part Two"
    # orden: vivos primero por calidad (4K antes que 1080p) y el muerto al final
    assert [o["nombre"][-10:] for o in ops][0].endswith("DV HDR Atmos"[-10:])
    assert "💀" in ops[-1]["etiqueta"]
    assert "🆓" in ops[0]["etiqueta"] and "DV" in ops[0]["etiqueta"]
    assert any("🆓50%" in o["etiqueta"] for o in ops)
    assert any("×2" in o["etiqueta"] for o in ops)
    # todas del mismo título: hay ficha con póster grande y los botones no repiten el título
    assert ficha["poster"].endswith("/w500/abc.jpg")
    assert not ops[0]["etiqueta"].startswith("Dune")


def test_buscar_filtra_resolucion_y_temporada(cfg, http):
    import unit3d
    http.rutas = rutas_api(DUNE)
    ops, _, que = unit3d.buscar("Dune 2160p")
    assert len(ops) == 2 and all("2160p" in o["etiqueta"] for o in ops)
    assert que == "Dune 2160p"
    http.rutas = rutas_api([])
    unit3d.buscar("The Bear S03E02")
    p = http.llamadas[-1]["params"]
    assert p["seasonNumber"] == 3 and p["episodeNumber"] == 2 and p["name"] == "The Bear"


def test_buscar_varios_titulos_pone_titulo_en_boton(cfg, http):
    import unit3d
    http.rutas = rutas_api([DUNE[0], t(9, "Dune 1984 1080p BluRay", "1080p", 9e9, 4, tmdb=841)])
    ops, ficha, _ = unit3d.buscar("Dune")
    assert ficha is None
    assert all(o["etiqueta"].startswith("Dune") for o in ops)


def test_enlace_imdb_lista_versiones(cfg, http):
    import analisis
    http.rutas = rutas_api(DUNE)
    res = analisis.analizar("https://m.imdb.com/es-es/title/tt15239678/?ref_=x")
    assert res[0] == "elegir" and len(res[2]) == 4 and res[3]
    assert http.llamadas[0]["params"]["imdbId"] == 15239678


def test_ficha_torrent_y_entrega_a_carpeta(cfg, http):
    import analisis
    import os

    def rutas(m, u, kw):
        if "/api/torrents/80338" in u:
            return Respuesta(json_={"data": DUNE[1]})
        return rutas_api(DUNE)(m, u, kw)
    http.rutas = rutas
    res = analisis.analizar("https://hd-olimpo.club/torrents/80338")
    assert res[0] == "hecho" and res[2]["titulo"].startswith("Dune")
    assert os.listdir(cfg.RUTA) == ["Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX.torrent"]
    # la descarga del .torrent no lleva la cabecera de la API, solo la rsskey en la URL
    descarga = [ll for ll in http.llamadas if "/torrent/download/" in ll["url"]][0]
    assert "Authorization" not in descarga["headers"]


def test_similares_filtra_categoria(cfg, http):
    import unit3d
    otra = t(7, "Dune serie 1080p", "1080p", 1e9, 5)
    otra["attributes"]["category_id"] = 2
    http.rutas = rutas_api(DUNE + [otra])
    ops, ficha = unit3d.similares("https://hd-olimpo.club", "1", "693134", "https://hd-olimpo.club/x")
    assert len(ops) == 4 and ficha["enlace"] == "https://hd-olimpo.club/x"
    q = parse_qs(urlparse(http.llamadas[0]["url"]).query) or http.llamadas[0]["params"]
    assert q["tmdbId"] == "693134"
