"""Manejadores de Telegram con objetos falsos (sin conectar a Telegram)."""

import asyncio
import types

from conftest import Respuesta
from test_unit3d import DUNE, rutas_api


class Mensaje:
    def __init__(self, texto="", chat_id=111, tipo="private"):
        self.text, self.caption = texto, None
        self.entities, self.caption_entities = (), ()
        self.chat_id = chat_id
        self.enviados = []
        self.photo = None

    async def reply_text(self, texto, **kw):
        m = Mensaje(texto)
        self.enviados.append(("texto", texto, kw))
        return m

    async def reply_photo(self, foto, caption=None, **kw):
        self.enviados.append(("foto", caption, kw))
        return Mensaje(caption)

    async def edit_text(self, texto, **kw):
        self.enviados.append(("editado", texto, kw))

    async def delete(self):
        pass


def update_de(msg, chat_id=111, tipo="private"):
    chat = types.SimpleNamespace(id=chat_id, type=tipo)
    return types.SimpleNamespace(effective_message=msg, effective_chat=chat, callback_query=None)


def contexto(args=None):
    return types.SimpleNamespace(bot_data={}, args=args or [])


def test_texto_sin_enlaces_en_privado_busca(cfg, http, monkeypatch):
    import bot
    monkeypatch.setattr(cfg, "PERMITIDOS", {111})
    http.rutas = rutas_api(DUNE)
    msg, ctx = Mensaje("Dune Part Two"), contexto()
    asyncio.run(bot.recibir_texto(update_de(msg), ctx))
    tipos = [e[0] for e in msg.enviados]
    assert tipos == ["texto", "foto"]               # «Buscando…» y la ficha con botones
    botones = msg.enviados[1][2]["reply_markup"].a[0]
    assert len(botones) == 4 + 2                    # 4 versiones + Todos + Cancelar


def test_grupo_no_autorizado_no_contesta(cfg, monkeypatch):
    import bot
    monkeypatch.setattr(cfg, "PERMITIDOS", {111})
    msg = Mensaje("hola")
    asyncio.run(bot.recibir_texto(update_de(msg, chat_id=-100999, tipo="supergroup"), contexto()))
    assert msg.enviados == []
    asyncio.run(bot.recibir_texto(update_de(msg, chat_id=222), contexto()))
    assert "No tienes permisos" in msg.enviados[0][1]


def test_todos_informa_de_cada_resultado(cfg, http, monkeypatch):
    import analisis
    import bot
    monkeypatch.setattr(cfg, "PERMITIDOS", {111})
    llamadas = []

    def ejecutar(op):
        llamadas.append(op["nombre"])
        if op["nombre"] == "falla":
            raise analisis.Aviso("Download Station: la tarea ya existe en Download Station.")
        return f"🧲 {op['nombre']} → Download Station"
    monkeypatch.setattr(analisis, "ejecutar", ejecutar)
    ctx = contexto()
    clave = bot.guardar_opciones(ctx, [{"tipo": "magnet", "nombre": n} for n in ("uno", "falla", "tres")])
    editados = []

    class Q:
        data = f"{clave}|all"
        message = types.SimpleNamespace(photo=None, chat_id=111)

        async def answer(self, *a):
            pass

        async def edit_message_reply_markup(self, **kw):
            pass

        async def edit_message_text(self, texto, **kw):
            editados.append(texto)

    upd = types.SimpleNamespace(callback_query=Q(), effective_chat=types.SimpleNamespace(id=111, type="private"))
    asyncio.run(bot.elegir(upd, ctx))
    assert llamadas == ["uno", "falla", "tres"]
    assert editados[0].count("✅") == 2 and "ya existe" in editados[0] and "(falla)" in editados[0]


def test_error_no_muestra_claves(cfg):
    import bot
    import requests
    e = requests.ConnectionError("https://hd-olimpo.club/torrent/download/1." + "a" * 32)
    assert "a" * 32 not in bot.texto_error(e)
    e = ValueError("fallo con " + cfg.API_TOKEN)
    assert cfg.API_TOKEN not in bot.texto_error(e)
