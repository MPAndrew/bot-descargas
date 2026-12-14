from conftest import torrent_de_prueba
from utilidades import (calidad, enmascarar, es_serie, extraer_elementos, info_torrent, limpiar,
                        orden_calidad, tam)


def test_info_torrent_valido():
    nombre, total = info_torrent(torrent_de_prueba())
    assert nombre == "Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX"
    assert total == 58 * 1024 ** 3


def test_info_torrent_rechaza_basura_y_truncados():
    assert info_torrent(b"<html>hola</html>") is None
    assert info_torrent(torrent_de_prueba()[:40]) is None
    assert info_torrent(b"d4:infoi3ee") is None          # info no es un diccionario
    assert info_torrent(b"") is None


def test_calidad_y_orden():
    assert calidad("Dune 2160p UHD BluRay REMUX HDR x265") == "4K REMUX HDR x265 BluRay"
    assert orden_calidad("x 1080p") < orden_calidad("x 720p") < orden_calidad("sin calidad")


def test_limpiar_no_sale_de_la_carpeta():
    assert limpiar("../../etc/passwd") == "passwd"
    assert "/" not in limpiar("a/b\\c")
    assert limpiar("..").startswith("descarga-")


def test_tam():
    assert tam(None) == "?"
    assert tam(512) == "512 B"
    assert tam(58 * 1024 ** 3) == "58.00 GiB"


def test_es_serie():
    assert es_serie("x", "Series") is True
    assert es_serie("x", "Películas") is False
    assert es_serie("The.Bear.S03E02.1080p", "") is True
    assert es_serie("Dune.2024.1080p", "") is False


def test_extraer_elementos():
    texto = ("mira https://hd-olimpo.club/torrents/123, y el hash 0123456789abcdef0123456789abcdef01234567 "
             "y tt0133093 y magnet:?xt=urn:btih:ABCDEFABCDEFABCDEFABCDEFABCDEFABCDEFABCD")
    items = extraer_elementos(texto, ["https://hd-olimpo.club/torrents/123"])
    assert items[0] == "https://hd-olimpo.club/torrents/123"           # sin duplicar ni coma final
    assert items.count("https://hd-olimpo.club/torrents/123") == 1
    assert "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567" in items
    assert "https://www.imdb.com/title/tt0133093/" in items
    # el hash que ya forma parte de un magnet no se duplica
    assert sum("ABCDEFABCDEF" in i for i in items) == 1


def test_imdb_dentro_de_url_no_se_duplica():
    items = extraer_elementos("https://www.imdb.com/title/tt0133093/")
    assert items == ["https://www.imdb.com/title/tt0133093/"]


def test_enmascarar(cfg):
    texto = ("GET https://hd-olimpo.club/torrent/download/5." + "a" * 32 +
             " Bearer TOKENAPI1234567890 api_token=TOKENAPI1234567890&x=1 cookie COOKIESECRETA "
             "https://api.telegram.org/bot123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi/getMe")
    limpio = enmascarar(texto)
    for secreto in ("a" * 32, "TOKENAPI1234567890", "COOKIESECRETA", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
        assert secreto not in limpio
