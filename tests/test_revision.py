"""Correcciones de la revisión de seguridad."""

import io
import os
import zipfile

import pytest

from conftest import Respuesta, torrent_de_prueba


def test_nombres_largos_en_bytes_conservan_extension():
    from utilidades import limpiar, nombre_torrent
    largo = "ドラマ" * 100 + ".mkv"                       # 900+ bytes en UTF-8
    n = limpiar(largo)
    assert n.endswith(".mkv") and len(n.encode()) <= 180
    t = nombre_torrent("Película " * 60)
    assert t.endswith(".torrent") and len(t.encode()) <= 190
    assert limpiar("corto.zip") == "corto.zip"


def test_enlaces_ocultos_solo_http_y_magnet():
    from utilidades import extraer_elementos
    items = extraer_elementos("", ["file:///etc/passwd", "tg://resolve?domain=x",
                                   "https://web.com/a", "magnet:?xt=urn:btih:abc"])
    assert items == ["https://web.com/a", "magnet:?xt=urn:btih:abc"]


def test_abrir_cierra_la_respuesta_si_hay_error(cfg, http):
    import requests
    from red import abrir, sesion
    respuestas = []

    def rutas(m, u, kw):
        respuestas.append(Respuesta(500))
        return respuestas[-1]
    http.rutas = rutas
    with pytest.raises(requests.HTTPError):
        abrir(sesion(), "https://web.com/x")
    assert respuestas[0].cerrada


def _zip(n):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(n):
            zf.writestr(f"carpeta/t{i}.torrent", torrent_de_prueba(f"peli{i}".encode()))
    return buf.getvalue()


def test_zip_con_demasiados_torrents(cfg):
    import bot
    from utilidades import Aviso
    with pytest.raises(Aviso, match="máximo"):
        bot.guardar_fichero(_zip(bot.MAX_TORRENTS_ZIP + 1), "muchos.zip")
    assert not os.path.exists(cfg.RUTA) or os.listdir(cfg.RUTA) == []


def test_zip_informa_de_cada_torrent_aunque_falle_uno(cfg, monkeypatch):
    import bot
    from utilidades import Aviso
    llamadas = []

    def guardar(data, nombre, categoria=None):
        llamadas.append(nombre)
        if nombre == "t1.torrent":
            raise Aviso("Download Station: la tarea ya existe en Download Station.")
        return f"🧲 {nombre}"
    monkeypatch.setattr(bot, "guardar_torrent", guardar)
    hechos = bot.guardar_fichero(_zip(3), "tres.zip")
    assert llamadas == ["t0.torrent", "t1.torrent", "t2.torrent"]
    assert hechos[0] == "🧲 t0.torrent" and hechos[1].startswith("⚠️ t1.torrent") and hechos[2] == "🧲 t2.torrent"


def test_puid_sin_pgid_no_conserva_el_grupo_root(cfg, monkeypatch):
    import bot
    hecho = {}
    monkeypatch.setattr(cfg, "PUID", 1026)
    monkeypatch.setattr(cfg, "PGID", -1)
    monkeypatch.setattr(bot.os, "geteuid", lambda: 0)
    monkeypatch.setattr(bot.os, "chown", lambda *a, **k: hecho.setdefault("chown", []).append((a, k)))
    monkeypatch.setattr(bot.os, "setgroups", lambda g: hecho.__setitem__("grupos", g))
    monkeypatch.setattr(bot.os, "setgid", lambda g: hecho.__setitem__("gid", g))
    monkeypatch.setattr(bot.os, "setuid", lambda u: hecho.__setitem__("uid", u))
    monkeypatch.setattr(bot.os, "umask", lambda m: 0)
    bot.soltar_privilegios()
    assert hecho["grupos"] == [] and hecho["gid"] == 1026 and hecho["uid"] == 1026
    assert all(k.get("follow_symlinks") is False for _, k in hecho["chown"])
