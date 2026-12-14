"""/perfil, /avisar y /avisos con respuestas simuladas."""

import asyncio
import types

from conftest import Respuesta
from test_bot import Mensaje, update_de
from test_unit3d import DUNE, rutas_api, t


# ---- avisos.py ----------------------------------------------------------------------
def test_interpretar():
    import avisos
    assert avisos.interpretar("Dune 2160p free") == ("Dune 2160p", True)
    assert avisos.interpretar("Freeleech The Bear S03") == ("The Bear S03", True)
    assert avisos.interpretar("Dune") == ("Dune", False)


def op(id_, free=0):
    return {"id": id_, "free": free, "nombre": f"t{id_}", "etiqueta": f"t{id_}"}


def test_solo_avisa_de_lo_nuevo_una_vez(tmp_path):
    from avisos import Avisos
    av = Avisos(str(tmp_path / "a.json"))
    a = av.añadir(1, "Dune", False, ["1", "2"])
    assert av.añadir(1, "dune", False, []) is a              # repetida: no se duplica
    hay = [op("1"), op("2")]
    assert av.revisar(lambda q: hay) == []
    hay.append(op("3"))
    res = av.revisar(lambda q: hay)
    assert [(x[0]["id"], [o["id"] for o in x[1]]) for x in res] == [(a["id"], ["3"])]
    assert av.revisar(lambda q: hay) == []                    # ya avisado
    # persiste
    assert Avisos(str(tmp_path / "a.json")).lista[0]["vistos"] == ["1", "2", "3"]


def test_solo_free_avisa_cuando_pasa_a_freeleech(tmp_path):
    import avisos
    av = avisos.Avisos(str(tmp_path / "a.json"))
    hay = [op("1", 100), op("2", 0)]
    a = av.añadir(1, "Dune", True, avisos.ya_vistos(hay, True))
    assert a["vistos"] == ["1"]
    assert av.revisar(lambda q: hay) == []                    # el 2 no es free
    hay[1] = op("2", 100)                                     # lo ponen en freeleech
    res = av.revisar(lambda q: hay)
    assert [o["id"] for o in res[0][1]] == ["2"]


def test_limite_y_borrar(tmp_path):
    import avisos
    av = avisos.Avisos(str(tmp_path / "a.json"))
    ids = [av.añadir(1, f"peli {i}", False, [])["id"] for i in range(avisos.MAX_POR_CHAT)]
    assert av.añadir(1, "una más", False, []) is None
    assert av.añadir(2, "otro chat", False, []) is not None
    assert av.borrar(2, ids[0]) is False                      # no se borran avisos de otro chat
    assert av.borrar(1, ids[0]) is True
    assert len(av.de_chat(1)) == avisos.MAX_POR_CHAT - 1


def test_un_error_en_un_aviso_no_para_los_demas(tmp_path):
    from avisos import Avisos
    av = Avisos(str(tmp_path / "a.json"))
    av.añadir(1, "falla", False, [])
    av.añadir(1, "Dune", False, [])

    def buscar(q):
        if q == "falla":
            raise RuntimeError("caído")
        return [op("9")]
    assert len(av.revisar(buscar)) == 1


# ---- unit3d ---------------------------------------------------------------------------------
def test_perfil_numeros_y_textos(cfg, http):
    import unit3d
    http.rutas = lambda m, u, kw: Respuesta(json_={
        "username": "andrew", "group": "Power User", "uploaded": 3 * 1024 ** 4, "downloaded": "1.50 TiB",
        "ratio": "2.00", "buffer": 1024 ** 4, "seeding": 120, "leeching": 2, "seedbonus": "15432.10",
        "hit_and_runs": 0})
    p = unit3d.perfil()
    assert http.llamadas[0]["url"] == "https://hd-olimpo.club/api/user"
    assert p["subido"] == "3.00 TiB" and p["bajado"] == "1.50 TiB" and p["buffer"] == "1.00 TiB"
    assert p["ratio"] == "2.00" and p["hnr"] == 0 and p["grupo"] == "Power User"


def test_busqueda_reciente_y_sin_orden_si_el_tracker_no_lo_admite(cfg, http):
    import unit3d

    def rutas(m, u, kw):
        if kw["params"].get("sortField"):
            return Respuesta(422, json_={"message": "sortField no válido"})
        return rutas_api(DUNE)(m, u, kw)
    http.rutas = rutas
    ops, _, _ = unit3d.buscar_todo("Dune", recientes=True)
    assert len(ops) == 4 and {o["id"] for o in ops} == {"1", "2", "3", "4"}
    assert http.llamadas[0]["params"]["sortDirection"] == "desc"
    assert "sortField" not in http.llamadas[1]["params"]
    assert {o["id"]: o["free"] for o in ops}["2"] == 100


# ---- bot ------------------------------------------------------------------------------------
def ctx(args=None):
    enviados = []

    async def send_message(chat, texto, **kw):
        enviados.append((chat, texto, kw))
    return types.SimpleNamespace(bot_data={}, args=args or [],
                                 bot=types.SimpleNamespace(send_message=send_message), enviados=enviados)


def test_avisar_y_recibir_novedad(cfg, http, monkeypatch):
    import bot
    monkeypatch.setattr(cfg, "PERMITIDOS", {111})
    datos = list(DUNE)
    http.rutas = lambda m, u, kw: rutas_api(datos)(m, u, kw)
    msg, c = Mensaje(), ctx(["Dune", "Part", "Two", "2160p"])
    asyncio.run(bot.cmd_avisar(update_de(msg), c))
    assert "Te avisaré" in msg.enviados[0][1] and "ya hay 2" in msg.enviados[0][1]

    asyncio.run(bot.revisar_avisos(c))
    assert c.enviados == []                                   # nada nuevo todavía

    datos.append(t(50, "Dune Part Two 2024 2160p UHD BluRay REMUX FraMeSToR", "2160p", 80e9, 3, free="100%"))
    asyncio.run(bot.revisar_avisos(c))
    chat, texto, kw = c.enviados[0]
    assert chat == 111 and "Novedad" in texto and "FraMeSToR" in texto
    filas = kw["reply_markup"].a[0]
    assert filas[0][0].a[0].startswith("📥") and "🆓" in filas[0][0].a[0]
    assert filas[-1][0].k["callback_data"].startswith("av|del|")
    # el botón de descarga funciona con el flujo normal y dura días, no una hora
    clave = filas[0][0].k["callback_data"].split("|")[0]
    assert c.bot_data["opciones"][clave]["cad"] == cfg.CADUCIDAD_BOTONES_AVISO


def test_avisar_sin_texto_explica_el_uso(cfg, monkeypatch):
    import bot
    monkeypatch.setattr(cfg, "PERMITIDOS", {111})
    msg = Mensaje()
    asyncio.run(bot.cmd_avisar(update_de(msg), ctx()))
    assert "Uso:" in msg.enviados[0][1]


def test_texto_perfil():
    import bot
    p = {"usuario": "andrew", "grupo": "Power User", "subido": "3.00 TiB", "bajado": "1.50 TiB",
         "ratio": "2.00", "buffer": "1.00 TiB", "seeding": "120", "leeching": "2", "bonus": "15432",
         "hnr": 2}
    texto = bot.texto_perfil(p)
    assert "<b>andrew</b>" in texto and "H&amp;R: 2" in texto and "Ratio: <b>2.00</b>" in texto
    assert "Sin H&amp;R" in bot.texto_perfil(dict(p, hnr=0))
