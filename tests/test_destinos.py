import os
import time

import pytest

from conftest import Respuesta


def test_magnet_sin_cliente_api_avisa(cfg):
    from destinos import guardar_magnet
    texto = guardar_magnet("magnet:?xt=urn:btih:abc&dn=Peli+2024")
    assert "Download Station no lo lee" in texto
    assert os.listdir(cfg.RUTA) == ["Peli 2024.magnet"]


def test_qbit_fails_es_un_error(cfg, http, monkeypatch):
    import destinos
    from utilidades import Aviso
    monkeypatch.setattr(cfg, "QBIT_URL", "http://qbit:8080")
    monkeypatch.setattr(destinos, "_qbit", None)
    http.rutas = lambda m, u, kw: Respuesta(200, "Fails.")
    with pytest.raises(Aviso):
        destinos.guardar_magnet("magnet:?xt=urn:btih:abc")


def test_descarga_directa_respeta_el_limite(cfg, http, monkeypatch):
    import destinos
    from utilidades import Aviso
    monkeypatch.setattr(cfg, "MAX_DESCARGA_GB", 1)
    http.rutas = lambda m, u, kw: Respuesta(200, b"x", {"Content-Length": str(5 * 1024 ** 3),
                                                       "Content-Type": "application/zip"})
    with pytest.raises(Aviso, match="límite"):
        destinos.descargar_archivo("https://web.com/grande.zip")


def test_descarga_directa_borra_el_parcial_si_se_pasa(cfg, http, monkeypatch):
    import destinos
    from utilidades import Aviso
    monkeypatch.setattr(cfg, "MAX_DESCARGA_GB", 0)
    monkeypatch.setattr(destinos.shutil, "disk_usage", lambda p: type("U", (), {"free": 3 * 1024 ** 2})())
    http.rutas = lambda m, u, kw: Respuesta(200, b"x" * (4 * 1024 ** 2), {"Content-Type": "application/zip"})
    with pytest.raises(Aviso):
        destinos.descargar_archivo("https://web.com/mentiroso.zip")
    assert os.listdir(cfg.RUTA_ARCHIVOS) == []


def test_descarga_directa_ok(cfg, http):
    import analisis
    http.rutas = lambda m, u, kw: Respuesta(200, b"PDF" * 1000, {"Content-Type": "application/pdf",
                                                                 "Content-Disposition": 'attachment; filename="doc.pdf"'})
    res = analisis.analizar("https://web.com/descargar?id=1")
    assert res == ("hecho", "📁 doc.pdf (2.93 KiB)")
    assert len(http.llamadas) == 1          # ya no se pide dos veces


def test_botones_caducan(cfg):
    import bot

    class Ctx:
        bot_data = {}
    c = Ctx()
    clave = bot.guardar_opciones(c, [{"tipo": "magnet"}])
    assert bot.sacar_opciones(c, clave) == [{"tipo": "magnet"}]
    assert bot.sacar_opciones(c, clave) is None         # solo se usa una vez
    vieja = bot.guardar_opciones(c, [{"tipo": "magnet"}])
    c.bot_data["opciones"][vieja]["t"] = time.time() - cfg.CADUCIDAD_BOTONES - 1
    bot.guardar_opciones(c, [])                          # al guardar otra, se purgan las caducadas
    assert vieja not in c.bot_data["opciones"]
