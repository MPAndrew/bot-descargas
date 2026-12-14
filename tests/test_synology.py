"""Download Station con respuestas simuladas de la API de Synology."""

import json
import os

import pytest

from conftest import Respuesta, torrent_de_prueba

APIS = {"SYNO.API.Auth": {"path": "entry.cgi", "maxVersion": 7},
        "SYNO.DownloadStation.Task": {"path": "DownloadStation/task.cgi", "maxVersion": 3},
        "SYNO.DownloadStation2.Task": {"path": "entry.cgi", "maxVersion": 2}}


class NASFalso:
    def __init__(self, apis=APIS):
        self.apis = apis
        self.logins = 0
        self.sid_valido = "SID1"
        self.tareas = []
        self.error_crear = None

    def __call__(self, m, u, kw):
        p = dict(kw.get("params") or {}, **(kw.get("data") or {}))
        if u.endswith("query.cgi"):
            return Respuesta(json_={"success": True, "data": self.apis})
        if p.get("api") == "SYNO.API.Auth":
            self.logins += 1
            if p["passwd"] != "clave":
                return Respuesta(json_={"success": False, "error": {"code": 400}})
            self.sid_valido = f"SID{self.logins}"
            return Respuesta(json_={"success": True, "data": {"sid": self.sid_valido}})
        if p.get("_sid") != self.sid_valido:
            return Respuesta(json_={"success": False, "error": {"code": 106}})
        if p["method"] == "create":
            if self.error_crear:
                return Respuesta(json_={"success": False, "error": {"code": self.error_crear}})
            return Respuesta(json_={"success": True, "data": {"task_id": ["dbid_42"]}})
        if p["method"] == "list":
            return Respuesta(json_={"success": True, "data": {"tasks": self.tareas}})
        return Respuesta(json_={"success": False, "error": {"code": 103}})


@pytest.fixture
def nas(cfg, http, monkeypatch):
    monkeypatch.setattr(cfg, "DS_URL", "http://nas:5000")
    monkeypatch.setattr(cfg, "DS_USER", "bot")
    monkeypatch.setattr(cfg, "DS_PASS", "clave")
    monkeypatch.setattr(cfg, "DS_DESTINO", "video/Descargas")
    monkeypatch.setattr(cfg, "DS_DESTINO_PELICULAS", "video/Películas")
    monkeypatch.setattr(cfg, "DS_DESTINO_SERIES", "video/Series")
    falso = NASFalso()
    http.rutas = falso
    return falso


def test_torrent_va_a_download_station_v2_con_destino(nas, http):
    from destinos import guardar_torrent
    import seguimiento
    seguimiento.chat_actual.set(555)
    texto = guardar_torrent(torrent_de_prueba(), "Dune.Part.Two.2024.2160p.torrent", "Películas")
    assert "Download Station" in texto and "video/Películas" in texto
    crear = [ll for ll in http.llamadas if (ll.get("data") or {}).get("method") == "create"][0]
    assert crear["url"] == "http://nas:5000/webapi/entry.cgi"
    assert crear["data"]["api"] == "SYNO.DownloadStation2.Task" and crear["data"]["version"] == 2
    assert crear["data"]["type"] == '"file"' and json.loads(crear["data"]["file"]) == ["torrent"]
    assert json.loads(crear["data"]["destination"]) == "video/Películas"
    assert "torrent" in crear["files"]
    pend = seguimiento.global_().pendientes
    assert pend[0]["chat"] == 555 and pend[0]["ids"] == ["dbid_42"]


def test_magnet_de_serie_va_a_series(nas, http):
    from destinos import guardar_magnet
    texto = guardar_magnet("magnet:?xt=urn:btih:abc&dn=The.Bear.S03.1080p")
    assert "video/Series" in texto
    crear = [ll for ll in http.llamadas if (ll.get("params") or {}).get("method") == "create"][0]
    assert crear["params"]["type"] == "url" and crear["params"]["destination"] == "video/Series"


def test_sin_datos_va_a_carpeta_por_defecto(nas):
    from destinos import guardar_torrent
    assert "video/Descargas" in guardar_torrent(torrent_de_prueba(b"algo.raro"), "algo.raro")


def test_vuelve_a_entrar_si_caduca_la_sesion(nas):
    import synology
    ds = synology.cliente()
    ds.añadir_url("magnet:?xt=urn:btih:abc")
    nas.sid_valido = "CADUCADO"
    ds.añadir_url("magnet:?xt=urn:btih:def")
    assert nas.logins == 2


def test_errores_legibles(nas, monkeypatch):
    import synology
    from utilidades import Aviso
    nas.error_crear = 409
    with pytest.raises(Aviso, match="ya existe"):
        synology.cliente().añadir_url("magnet:?xt=urn:btih:abc")
    monkeypatch.setattr(synology, "_cliente", None)
    monkeypatch.setattr(__import__("config"), "DS_PASS", "mala")
    with pytest.raises(Aviso, match="contraseña"):
        synology.cliente().añadir_url("magnet:?xt=urn:btih:abc")


def test_dsm6_usa_api_v1(nas, http):
    import synology
    nas.apis = {k: v for k, v in APIS.items() if k != "SYNO.DownloadStation2.Task"}
    synology.cliente().añadir_url("magnet:?xt=urn:btih:abc", "video")
    crear = [ll for ll in http.llamadas if (ll.get("data") or {}).get("method") == "create"][0]
    assert crear["data"]["api"] == "SYNO.DownloadStation.Task" and crear["data"]["uri"].startswith("magnet:")


def test_listado_y_aviso_al_terminar(nas, tmp_path):
    import synology
    from seguimiento import Seguimiento
    nas.tareas = [
        {"id": "dbid_42", "title": "Dune", "size": 1000, "status": "seeding",
         "additional": {"transfer": {"size_downloaded": 1000, "speed_download": 0}}},
        {"id": "dbid_43", "title": "The Bear S03", "size": 1000, "status": 2,
         "additional": {"transfer": {"size_downloaded": 250, "speed_download": 5 * 1024 ** 2}}},
    ]
    tareas = synology.cliente().tareas()
    assert [t["estado"] for t in tareas] == ["seeding", "downloading"]
    seg = Seguimiento(str(tmp_path / "s.json"))
    seg.añadir(1, ["dbid_42"], "Dune")
    seg.añadir(2, [], "The Bear S03")           # sin id: se busca por título
    avisos = seg.revisar(tareas)
    assert avisos == [(1, "✅ Descarga terminada: Dune (1000 B)")]
    assert seg.pendientes[0]["ids"] == ["dbid_43"]
    # sobrevive a un reinicio
    assert Seguimiento(str(tmp_path / "s.json")).pendientes[0]["titulo"] == "The Bear S03"


def test_estado_en_texto(nas):
    import bot
    tareas = [{"id": "1", "titulo": "Dune <4K>", "tamaño": 100, "bajado": 25, "velocidad": 2048,
               "estado": "downloading"},
              {"id": "2", "titulo": "Otra", "tamaño": 100, "bajado": 100, "velocidad": 0, "estado": "finished"}]
    texto = bot.texto_estado(tareas)
    assert "25%" in texto and "2.00 KiB/s" in texto and "&lt;4K&gt;" in texto and "1 terminadas" in texto
