"""Las claves del tracker y las cookies no deben salir hacia otros dominios."""

import pytest

from conftest import Respuesta, torrent_de_prueba


def test_es_tracker(cfg):
    from red import es_tracker
    assert es_tracker("https://hd-olimpo.club/torrents/1")
    assert es_tracker("https://www.hd-olimpo.club/torrents/1")
    assert not es_tracker("https://hd-olimpo.club.evil.com/torrents/1")
    assert not es_tracker("https://evilhd-olimpo.club/torrents/1")
    assert not es_tracker("https://otra.web/torrents/1")


def test_enlace_unit3d_de_otro_dominio_no_recibe_claves(cfg, http):
    import analisis
    http.rutas = lambda m, u, kw: Respuesta(200, "<html>nada</html>", {"Content-Type": "text/html"})
    with pytest.raises(Exception):
        analisis.analizar("https://otra.web/torrents/12345")
    for ll in http.llamadas:
        assert "Authorization" not in ll["headers"]
        assert "Cookie" not in ll["headers"]
        assert cfg.RSSKEY not in ll["url"]
        assert cfg.API_TOKEN not in str(ll.get("params"))


def test_cookies_no_siguen_una_redireccion_a_otro_dominio(cfg, http):
    from red import abrir, sesion

    def rutas(m, u, kw):
        if "hd-olimpo.club" in u:
            return Respuesta(302, headers={"Location": "https://cdn.otro.com/f.torrent"})
        return Respuesta(200, torrent_de_prueba(), {"Content-Type": "application/x-bittorrent"})
    http.rutas = rutas
    abrir(sesion(), "https://hd-olimpo.club/descarga")
    assert http.llamadas[0]["headers"].get("Cookie") == cfg.COOKIES
    assert "Cookie" not in http.llamadas[1]["headers"]


def test_api_rechaza_dominios_ajenos(cfg):
    import unit3d
    from utilidades import Aviso
    with pytest.raises(Aviso):
        unit3d.api("https://otra.web")


def test_sin_tracker_url_no_se_usan_claves(cfg, http, monkeypatch):
    import analisis
    monkeypatch.setattr(cfg, "TRACKERS", [])
    monkeypatch.setattr(cfg, "TRACKER", "")
    http.rutas = lambda m, u, kw: Respuesta(200, "<html></html>", {"Content-Type": "text/html"})
    with pytest.raises(Exception):
        analisis.analizar("https://hd-olimpo.club/torrents/1")
    assert all("Authorization" not in ll["headers"] and "Cookie" not in ll["headers"]
               for ll in http.llamadas)
