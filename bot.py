#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bot de Telegram para descargar "lo que sea" en tu NAS enviándoselo al bot.

Acepta:
  - Fichas y páginas de "similares" de trackers UNIT3D (HD-Olimpo...), y búsquedas con /buscar
  - Enlaces de IMDb o TMDB (muestra las versiones que hay en el tracker)
  - Enlace a una web con torrents, enlace directo a un .torrent, magnet o hash (btih)
  - Enlace de vídeo/audio (YouTube, Twitter/X, Instagram, TikTok, Vimeo... todo lo que soporta yt-dlp)
  - Enlace directo a cualquier archivo (zip, pdf, mkv, iso...)
  - Ficheros enviados al bot (.torrent, .zip con torrents, o cualquier otro archivo)

Los torrents van a Download Station (por API), a qBittorrent o a la carpeta vigilada.

Basado en https://github.com/tzinm/descargas-bcpt
"""

import asyncio
import io
import logging
import logging.handlers
import os
import re
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor

import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType, ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

import analisis
import avisos
import config as C
import seguimiento
import synology
import unit3d
from destinos import guardar_magnet, guardar_torrent
from utilidades import (Aviso, enmascarar, esc, extraer_elementos, info_torrent, limpiar,
                        ruta_libre, tam)

log = logging.getLogger("bot")


# --------------------------------------------------------------------------
# Registro: nunca escribe claves y rota el fichero para que no crezca sin fin
# --------------------------------------------------------------------------
class FormatoSinClaves(logging.Formatter):
    def format(self, record):
        return enmascarar(super().format(record))


def configurar_registro():
    fmt = FormatoSinClaves("%(asctime)s - %(levelname)s - %(name)s - %(message)s")
    manejadores = [logging.StreamHandler()]
    try:
        os.makedirs(C.RUTA_CONFIG, exist_ok=True)
        manejadores.append(logging.handlers.RotatingFileHandler(
            os.path.join(C.RUTA_CONFIG, "bot.log"), maxBytes=2 * 1024 * 1024, backupCount=3,
            encoding="utf-8"))
    except OSError as e:
        print(f"No se puede escribir el registro en {C.RUTA_CONFIG} ({e}); solo por consola")
    for m in manejadores:
        m.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=manejadores, force=True)
    for ruidoso in ("httpx", "httpcore", "apscheduler", "urllib3"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)


def soltar_privilegios():
    """Si se definen PUID/PGID (como en los contenedores de Synology), deja de ser root."""
    if C.PUID < 0 or os.geteuid() != 0:
        return
    for carpeta in (C.RUTA, C.RUTA_ARCHIVOS, C.RUTA_CONFIG):
        try:
            os.makedirs(carpeta, exist_ok=True)
        except OSError:
            pass
    # Sin PGID se usa el mismo número que PUID: nunca se conserva el grupo root (0)
    gid = C.PGID if C.PGID >= 0 else C.PUID
    if C.PGID < 0:
        log.warning("PUID sin PGID: uso gid=%s. Define PGID (en Synology suele ser 100).", gid)
    try:   # la carpeta de configuración es del bot; las de descargas son del usuario
        for raiz, dirs, archivos in os.walk(C.RUTA_CONFIG):
            for n in [raiz] + [os.path.join(raiz, x) for x in dirs + archivos]:
                os.chown(n, C.PUID, gid, follow_symlinks=False)
    except OSError as e:
        log.warning("No se pudo cambiar el dueño de %s (%s)", C.RUTA_CONFIG, e)
    os.setgroups([])
    os.setgid(gid)
    os.setuid(C.PUID)
    os.umask(0o002)
    log.info("Ejecutando como uid=%s gid=%s", os.getuid(), os.getgid())


# --------------------------------------------------------------------------
# Permisos
# --------------------------------------------------------------------------
def autorizado(update: Update) -> bool:
    chat = update.effective_chat
    return bool(chat) and chat.id in C.PERMITIDOS


def es_privado(update: Update) -> bool:
    return bool(update.effective_chat) and update.effective_chat.type == ChatType.PRIVATE


async def denegar(update: Update):
    """En privado avisa; en grupos no contesta para no llenar el chat."""
    if es_privado(update):
        await update.effective_message.reply_text("No tienes permisos suficientes para utilizar el bot")
    log.info("Acceso denegado al chat %s", update.effective_chat.id if update.effective_chat else "?")


# --------------------------------------------------------------------------
# Respuestas
# --------------------------------------------------------------------------
async def responder(aviso, msg, texto, **kw):
    """Edita el mensaje de 'Procesando…'; si Telegram no deja, manda uno nuevo."""
    try:
        await aviso.edit_text(texto, **kw)
    except Exception as e:
        log.warning("No se pudo editar el mensaje (%s); envío uno nuevo", e)
        try:
            await msg.reply_text(texto, **kw)
        except Exception as e2:
            log.warning("Tampoco con formato (%s); envío texto plano", e2)
            kw.pop("parse_mode", None)
            await msg.reply_text(re.sub(r"<[^>]+>", "", texto), **kw)


def texto_ficha(f, extra=""):
    lineas = [f"<b>{esc(f.get('titulo') or '')}</b>", ""]
    if f.get("uploader"):
        lineas.append(f"⬆️ Uploader: {esc(f['uploader'])}")
    if f.get("tipo"):
        lineas.append(f"⚙️ Tipo: {esc(f['tipo'])}")
    if f.get("enlace"):
        lineas.append(f"🔗 Enlace: {esc(f['enlace'])}")
    if extra:
        lineas += ["", extra]
    return "\n".join(lineas)[:1024]


async def enviar_ficha(aviso, msg, ficha, extra="", markup=None):
    """Sustituye el 'Procesando…' por la carátula con los datos (o texto si no hay carátula)."""
    texto = texto_ficha(ficha, extra)
    try:
        if ficha.get("poster"):
            await msg.reply_photo(ficha["poster"], caption=texto, parse_mode=ParseMode.HTML,
                                  reply_markup=markup)
        else:
            await msg.reply_text(texto, parse_mode=ParseMode.HTML, reply_markup=markup,
                                 disable_web_page_preview=True)
        try:
            await aviso.delete()
        except Exception:
            pass
    except Exception as e:
        log.warning("No se pudo enviar la ficha (%s)", e)
        await responder(aviso, msg, texto, parse_mode=ParseMode.HTML, reply_markup=markup)


def texto_error(e):
    if isinstance(e, Aviso):
        return f"⚠️ {e}"
    if isinstance(e, requests.HTTPError) and e.response is not None:
        return f"⚠️ La web respondió con error {e.response.status_code}."
    if isinstance(e, requests.ConnectionError):
        return "⚠️ No se pudo conectar (¿la web o el NAS están caídos?)."
    if isinstance(e, requests.Timeout):
        return "⚠️ La web ha tardado demasiado en responder."
    return f"⚠️ No he podido procesarlo: {esc(enmascarar(str(e)))[:300]}"


# --------------------------------------------------------------------------
# Opciones con botones (caducan para no acumular torrents en memoria)
# --------------------------------------------------------------------------
def guardar_opciones(context, opciones, caducidad=None):
    ahora = time.time()
    pendientes = context.bot_data.setdefault("opciones", {})
    for k in [k for k, v in pendientes.items() if ahora - v["t"] > v.get("cad", C.CADUCIDAD_BOTONES)]:
        del pendientes[k]
    clave = uuid.uuid4().hex[:10]
    pendientes[clave] = {"t": ahora, "ops": opciones, "cad": caducidad or C.CADUCIDAD_BOTONES}
    return clave


def sacar_opciones(context, clave):
    v = context.bot_data.setdefault("opciones", {}).pop(clave, None)
    if not v or time.time() - v["t"] > v.get("cad", C.CADUCIDAD_BOTONES):
        return None
    return v["ops"]


async def mostrar_resultado(res, aviso, msg, context):
    if res[0] == "hecho":
        if len(res) > 2 and res[2]:
            await enviar_ficha(aviso, msg, res[2], f"✅ {esc(res[1])}")
        else:
            await responder(aviso, msg, f"✅ {esc(res[1])}", parse_mode=ParseMode.HTML)
        return

    pregunta, opciones = res[1], res[2]
    ficha = res[3] if len(res) > 3 else None
    clave = guardar_opciones(context, opciones)
    botones = [[InlineKeyboardButton(o["etiqueta"][:64], callback_data=f"{clave}|{i}")]
               for i, o in enumerate(opciones)]
    if opciones[0]["tipo"] != "ytdlp" and 1 < len(opciones) <= 10:
        botones.append([InlineKeyboardButton("📥 Todos", callback_data=f"{clave}|all")])
    botones.append([InlineKeyboardButton("❌ Cancelar", callback_data=f"{clave}|no")])
    if ficha:
        await enviar_ficha(aviso, msg, ficha, esc(pregunta), markup=InlineKeyboardMarkup(botones))
    else:
        await responder(aviso, msg, pregunta, reply_markup=InlineKeyboardMarkup(botones))


async def en_hilo(funcion, *args):
    """Ejecuta código bloqueante fuera del bucle, recordando qué chat lo ha pedido."""
    return await asyncio.to_thread(funcion, *args)


async def procesar_item(item, msg, context):
    log.info("Procesando %s", item)
    seguimiento.chat_actual.set(msg.chat_id)
    aviso = await msg.reply_text("🔎 Procesando…")
    try:
        if item.startswith("magnet:"):
            res = ("hecho", await en_hilo(guardar_magnet, item))
        else:
            res = await en_hilo(analisis.analizar, item)
    except Exception as e:
        if not isinstance(e, (Aviso, requests.RequestException)):
            log.exception("Error procesando %s", item)
        else:
            log.info("Sin éxito con %s: %s", item, e)
        await responder(aviso, msg, texto_error(e), parse_mode=ParseMode.HTML)
        return
    log.info("Resultado: %s", res[0] if res[0] != "hecho" else res[1])
    await mostrar_resultado(res, aviso, msg, context)


async def procesar_busqueda(texto, msg, context):
    log.info("Buscando %s", texto)
    seguimiento.chat_actual.set(msg.chat_id)
    aviso = await msg.reply_text(f"🔎 Buscando «{texto}»…")
    try:
        res = await en_hilo(analisis.buscar, texto)
    except Exception as e:
        if not isinstance(e, (Aviso, requests.RequestException)):
            log.exception("Error buscando %s", texto)
        await responder(aviso, msg, texto_error(e), parse_mode=ParseMode.HTML)
        return
    await mostrar_resultado(res, aviso, msg, context)


# --------------------------------------------------------------------------
# Manejadores
# --------------------------------------------------------------------------
def elementos_de(msg):
    ocultos = [e.url for e in tuple(msg.entities or ()) + tuple(msg.caption_entities or ())
               if e.type == "text_link"]
    return extraer_elementos(msg.text or msg.caption or "", ocultos)


async def recibir_texto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not autorizado(update):
        return await denegar(update)
    items = elementos_de(msg)
    if items:
        for item in items:
            await procesar_item(item, msg, context)
        return
    texto = (msg.text or "").strip()
    # En privado, un texto sin enlaces se toma como búsqueda en el tracker
    if es_privado(update) and C.TRACKER and C.API_TOKEN and 2 <= len(texto) <= 100:
        return await procesar_busqueda(texto, msg, context)
    if es_privado(update):
        await msg.reply_text("Envíame un enlace, un magnet, un hash o un archivo. /ayuda")


AYUDA = """<b>Qué puedes mandarme</b>

🔗 Ficha o «similares» de tu tracker → descargo el .torrent o te dejo elegir versión
🔎 <code>/buscar Dune 2160p</code> o <code>/buscar The Bear S03E02</code> → busco en el tracker
🔔 <code>/avisar Dune 2160p</code> → te aviso cuando aparezca una versión nueva (añade <code>free</code> para solo freeleech). <code>/avisos</code> para verlos y borrarlos
👤 <code>/perfil</code> → tu ratio, buffer y H&amp;R en el tracker
🎞 Enlace de IMDb o TMDB (o un <code>tt1234567</code>) → versiones disponibles en el tracker
🧲 Magnet, hash o .torrent → al cliente de torrents
🎬 YouTube, X, Instagram, TikTok… → eliges calidad o solo audio
📁 Enlace directo o archivo enviado → a la carpeta de archivos

📊 <code>/estado</code> → descargas en curso en Download Station

En privado también puedes escribir solo el título para buscarlo."""


async def cmd_ayuda(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return await denegar(update)
    await update.effective_message.reply_text(AYUDA, parse_mode=ParseMode.HTML)


async def cmd_buscar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return await denegar(update)
    texto = " ".join(context.args or []).strip()
    if not texto:
        await update.effective_message.reply_text(
            "Uso: <code>/buscar título [S01E02] [2160p|1080p|720p]</code>", parse_mode=ParseMode.HTML)
        return
    await procesar_busqueda(texto, update.effective_message, context)


def texto_estado(tareas):
    activas = [t for t in tareas if t["estado"] not in synology.TERMINADO]
    terminadas = len(tareas) - len(activas)
    if not activas:
        return f"😴 Nada descargándose ahora mismo. ({terminadas} terminadas en la lista)"
    activas.sort(key=lambda t: (t["estado"] != "downloading", -t["velocidad"]))
    lineas = [f"<b>{len(activas)} descargas activas</b>", ""]
    for t in activas[:15]:
        pct = f"{100 * t['bajado'] / t['tamaño']:.0f}%" if t["tamaño"] else "?"
        vel = f" · {tam(t['velocidad'])}/s" if t["velocidad"] else ""
        lineas.append(f"{synology.ESTADOS_ES.get(t['estado'], t['estado'])} · {pct}{vel}\n"
                      f"   {esc(t['titulo'][:70])}")
    if len(activas) > 15:
        lineas.append(f"… y {len(activas) - 15} más")
    if terminadas:
        lineas += ["", f"✅ {terminadas} terminadas o compartiendo"]
    return "\n".join(lineas)


async def cmd_estado(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return await denegar(update)
    msg = update.effective_message
    ds = synology.cliente()
    if not ds:
        await msg.reply_text("/estado solo funciona con Download Station por API (configura ds_url).")
        return
    try:
        tareas = await asyncio.to_thread(ds.tareas)
    except Exception as e:
        await msg.reply_text(texto_error(e), parse_mode=ParseMode.HTML)
        return
    await msg.reply_text(texto_estado(tareas), parse_mode=ParseMode.HTML)


# --------------------------------------------------------------------------
# /perfil
# --------------------------------------------------------------------------
def texto_perfil(p):
    hnr = p["hnr"]
    lineas = [f"👤 <b>{esc(p['usuario'])}</b>" + (f" · {esc(p['grupo'])}" if p["grupo"] else ""), "",
              f"⬆️ Subido: {esc(p['subido'])}", f"⬇️ Bajado: {esc(p['bajado'])}",
              f"⚖️ Ratio: <b>{esc(p['ratio'])}</b>", f"🛟 Buffer: {esc(p['buffer'])}", "",
              f"🌱 Compartiendo: {esc(p['seeding'])}", f"📥 Descargando: {esc(p['leeching'])}",
              f"💰 Bonus: {esc(p['bonus'])}"]
    if hnr is not None:
        lineas.append("✅ Sin H&amp;R" if hnr == 0 else f"⚠️ <b>H&amp;R: {hnr}</b>")
    return "\n".join(lineas)


async def cmd_perfil(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return await denegar(update)
    msg = update.effective_message
    try:
        p = await asyncio.to_thread(unit3d.perfil)
    except Exception as e:
        if not isinstance(e, (Aviso, requests.RequestException)):
            log.exception("Error en /perfil")
        await msg.reply_text(texto_error(e), parse_mode=ParseMode.HTML)
        return
    await msg.reply_text(texto_perfil(p), parse_mode=ParseMode.HTML)


# --------------------------------------------------------------------------
# /avisar y /avisos
# --------------------------------------------------------------------------
def buscar_para_aviso(busqueda):
    return unit3d.buscar_todo(busqueda, recientes=True)[0]


async def cmd_avisar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return await denegar(update)
    msg = update.effective_message
    texto = " ".join(context.args or []).strip()
    if not texto:
        await msg.reply_text("Uso: <code>/avisar título [S01E02] [2160p|1080p|720p] [free]</code>\n"
                             "Ejemplo: <code>/avisar Dune Part Two 2160p</code>\n"
                             "Con <code>free</code> solo te aviso si sale en freeleech.\n"
                             "Para ver o borrar tus avisos: /avisos", parse_mode=ParseMode.HTML)
        return
    busqueda, solo_free = avisos.interpretar(texto)
    try:
        ops = await asyncio.to_thread(buscar_para_aviso, busqueda)   # también valida la búsqueda
    except Exception as e:
        await msg.reply_text(texto_error(e), parse_mode=ParseMode.HTML)
        return
    a = avisos.global_().añadir(msg.chat_id, busqueda, solo_free, avisos.ya_vistos(ops, solo_free))
    if a is None:
        await msg.reply_text(f"⚠️ Ya tienes {avisos.MAX_POR_CHAT} avisos. Borra alguno con /avisos.")
        return
    minutos = C.AVISOS_INTERVALO // 60
    lineas = [f"🔔 Te avisaré cuando aparezca algo nuevo para «{esc(avisos.descripcion(a))}».",
              f"Lo reviso cada {minutos} minutos."]
    if ops:
        lineas.append(f"Ahora mismo ya hay {len(ops)}; para verlas: <code>/buscar {esc(busqueda)}</code>")
    await msg.reply_text("\n".join(lineas), parse_mode=ParseMode.HTML)


def teclado_avisos(lista):
    return InlineKeyboardMarkup([[InlineKeyboardButton(f"🗑 {avisos.descripcion(a)}"[:64],
                                                       callback_data=f"av|del|{a['id']}")] for a in lista])


async def cmd_avisos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not autorizado(update):
        return await denegar(update)
    msg = update.effective_message
    lista = avisos.global_().de_chat(msg.chat_id)
    if not lista:
        await msg.reply_text("No tienes avisos. Crea uno con <code>/avisar título</code>.",
                             parse_mode=ParseMode.HTML)
        return
    await msg.reply_text(f"🔔 Tienes {len(lista)} avisos. Pulsa uno para borrarlo:",
                         reply_markup=teclado_avisos(lista))


async def cb_avisos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not autorizado(update):
        await q.answer("No autorizado")
        return
    partes = q.data.split("|")
    if len(partes) == 3 and partes[1] == "del":
        borrado = avisos.global_().borrar(q.message.chat_id, partes[2])
        await q.answer("Aviso borrado" if borrado else "Ese aviso ya no existe")
        lista = avisos.global_().de_chat(q.message.chat_id)
        try:
            if q.message.text and q.message.text.startswith("🔔 Tienes"):     # la lista de /avisos
                if lista:
                    await q.edit_message_text(f"🔔 Tienes {len(lista)} avisos. Pulsa uno para borrarlo:",
                                              reply_markup=teclado_avisos(lista))
                else:
                    await q.edit_message_text("🔕 Ya no tienes avisos.")
            else:                                                             # un aviso recibido
                await q.edit_message_reply_markup(reply_markup=None)
        except Exception as e:
            log.warning("No se pudo actualizar la lista de avisos (%s)", e)
    else:
        await q.answer()


async def revisar_avisos(context: ContextTypes.DEFAULT_TYPE):
    """Tarea periódica: busca novedades para cada aviso y manda un mensaje con botones."""
    av = avisos.global_()
    if not av.lista:
        return
    for a, nuevas in await asyncio.to_thread(av.revisar, buscar_para_aviso):
        nuevas = nuevas[:10]
        clave = guardar_opciones(context, nuevas, caducidad=C.CADUCIDAD_BOTONES_AVISO)
        botones = [[InlineKeyboardButton(("📥 " + o["etiqueta"])[:64], callback_data=f"{clave}|{i}")]
                   for i, o in enumerate(nuevas)]
        botones.append([InlineKeyboardButton("🔕 Dejar de avisar", callback_data=f"av|del|{a['id']}")])
        texto = (f"🔔 <b>Novedad para «{esc(avisos.descripcion(a))}»</b>\n"
                 + "\n".join(f"• {esc(o['nombre'])}" for o in nuevas))
        try:
            await context.bot.send_message(a["chat"], texto[:4000], parse_mode=ParseMode.HTML,
                                           reply_markup=InlineKeyboardMarkup(botones))
        except Exception as e:
            log.warning("No se pudo mandar el aviso al chat %s: %s", a["chat"], e)


async def editar_eleccion(q, texto):
    """Pone el resultado bajo la ficha (foto o texto) y quita los botones."""
    m = q.message
    try:
        if m.photo:
            base = m.caption_html or ""
            await q.edit_message_caption(caption=(base + "\n\n" + texto)[:1024], parse_mode=ParseMode.HTML)
        else:
            await q.edit_message_text(texto, parse_mode=ParseMode.HTML)
    except Exception as e:
        log.warning("No se pudo editar la elección (%s)", e)
        await m.reply_text(re.sub(r"<[^>]+>", "", texto))


async def elegir(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not autorizado(update):
        await q.answer("No autorizado")
        return
    await q.answer()
    try:
        clave, sel = q.data.split("|", 1)
    except ValueError:
        return
    opciones = sacar_opciones(context, clave)
    if sel == "no":
        await editar_eleccion(q, "❌ Cancelado.")
        return
    try:
        elegidos = opciones if sel == "all" else [opciones[int(sel)]]
    except (TypeError, ValueError, IndexError):
        await editar_eleccion(q, "⌛ Esta selección ha caducado, vuelve a enviar el enlace.")
        return
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    seguimiento.chat_actual.set(q.message.chat_id)
    lineas = []
    for o in elegidos:        # uno a uno: si falla uno, los demás siguen y se informa de todo
        try:
            lineas.append("✅ " + esc(await en_hilo(analisis.ejecutar, o)))
        except Exception as e:
            if not isinstance(e, (Aviso, requests.RequestException)):
                log.exception("Error al ejecutar opción")
            nombre = o.get("nombre") or o.get("etiqueta") or ""
            lineas.append(f"{texto_error(e)}" + (f" ({esc(nombre[:60])})" if len(elegidos) > 1 else ""))
    await editar_eleccion(q, "\n".join(lineas))


MAX_TORRENTS_ZIP = 50


def guardar_fichero(data, nombre):
    """Trabajo bloqueante de recibir_fichero: torrent, zip con torrents o archivo normal."""
    hechos = []
    if info_torrent(data):
        hechos.append(guardar_torrent(data, nombre))
    elif data[:2] == b"PK" and nombre.lower().endswith(".zip"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                candidatos = [zi for zi in zf.infolist()
                              if zi.filename.lower().endswith(".torrent") and zi.file_size <= C.MAX_TORRENT_BYTES]
                if len(candidatos) > MAX_TORRENTS_ZIP:
                    raise Aviso(f"El zip tiene {len(candidatos)} torrents; el máximo es {MAX_TORRENTS_ZIP}.")
                for zi in candidatos:
                    contenido = zf.read(zi)
                    if not info_torrent(contenido):
                        continue
                    try:
                        hechos.append(guardar_torrent(contenido, os.path.basename(zi.filename)))
                    except Exception as e:
                        hechos.append(f"⚠️ {os.path.basename(zi.filename)}: {enmascarar(e)}")
        except zipfile.BadZipFile:
            pass
    if not hechos:   # archivo normal (o zip sin torrents)
        destino = ruta_libre(C.RUTA_ARCHIVOS, limpiar(nombre))
        with open(destino, "wb") as fh:
            fh.write(data)
        hechos.append(f"📁 {os.path.basename(destino)} ({tam(len(data))})")
    return hechos


async def recibir_fichero(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cualquier archivo enviado al bot (.torrent, .zip con torrents, vídeo, documento...)."""
    msg = update.effective_message
    if not autorizado(update):
        return await denegar(update)
    adj = msg.document or msg.video or msg.audio or msg.voice
    es_imagen = msg.photo or (msg.document and (msg.document.mime_type or "").startswith("image/"))
    if adj is None or es_imagen:   # pósters: no se guardan, solo se procesan los enlaces del pie
        for item in elementos_de(msg):
            await procesar_item(item, msg, context)
        return
    nombre = getattr(adj, "file_name", None) or f"{type(adj).__name__.lower()}-{adj.file_unique_id}"
    if (adj.file_size or 0) > 20 * 1024 * 1024:
        await msg.reply_text("⚠️ Telegram no deja a los bots bajar archivos de más de 20 MB. "
                             "Envíame mejor el enlace.")
        return
    seguimiento.chat_actual.set(msg.chat_id)
    try:
        f = await context.bot.get_file(adj.file_id)
        data = bytes(await f.download_as_bytearray())
        hechos = await en_hilo(guardar_fichero, data, nombre)
    except Exception as e:
        log.exception("Error con el fichero %s", nombre)
        await msg.reply_text(texto_error(e), parse_mode=ParseMode.HTML)
        return
    await msg.reply_text("\n".join(esc(h) if h.startswith("⚠️") else "✅ " + esc(h) for h in hechos),
                         parse_mode=ParseMode.HTML)

    if msg.caption:   # enlaces en el pie del archivo
        for item in elementos_de(msg):
            await procesar_item(item, msg, context)


async def revisar_descargas(context: ContextTypes.DEFAULT_TYPE):
    """Tarea periódica: avisa de las descargas de Download Station que han terminado."""
    ds = synology.cliente()
    seg = seguimiento.global_()
    if not ds or not seg.pendientes:
        return
    try:
        tareas = await asyncio.to_thread(ds.tareas)
    except Exception as e:
        log.warning("No se pudo consultar Download Station: %s", e)
        return
    for chat, texto in await asyncio.to_thread(seg.revisar, tareas):
        try:
            await context.bot.send_message(chat, esc(texto), parse_mode=ParseMode.HTML)
        except Exception as e:
            log.warning("No se pudo avisar al chat %s: %s", chat, e)


async def error(update, context):
    log.error("Error no controlado: %s", context.error, exc_info=context.error)


async def al_arrancar(app: Application):
    # Más hilos para que varias descargas largas (yt-dlp, archivos) no bloqueen al resto
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=16))
    if C.TRACKER and C.API_TOKEN:
        if app.job_queue:
            app.job_queue.run_repeating(revisar_avisos, interval=C.AVISOS_INTERVALO, first=120)
        else:
            log.warning("Sin job-queue: /avisar no funcionará (instala python-telegram-bot[job-queue]).")
    if synology.cliente() and C.DS_AVISAR:
        if app.job_queue:
            app.job_queue.run_repeating(revisar_descargas, interval=C.DS_INTERVALO, first=60)
        else:
            log.warning("Sin job-queue: no se avisará al terminar las descargas "
                        "(instala python-telegram-bot[job-queue]).")


def comprobar_config():
    if not C.TOKEN:
        raise SystemExit("Falta la variable token.")
    if not C.PERMITIDOS:
        raise SystemExit("Define al menos la variable usuario1 (o grupo1).")
    if (C.API_TOKEN or C.RSSKEY) and not C.TRACKERS:
        log.warning("Hay api_token/rsskey pero no tracker_url: no se usarán (configura "
                    "tracker_url=https://tu-tracker para activarlos).")


def main():
    configurar_registro()
    soltar_privilegios()
    comprobar_config()
    app = (Application.builder().token(C.TOKEN).concurrent_updates(True)
           .post_init(al_arrancar).build())
    app.add_handler(CommandHandler(["start", "ayuda", "help"], cmd_ayuda))
    app.add_handler(CommandHandler("buscar", cmd_buscar))
    app.add_handler(CommandHandler("estado", cmd_estado))
    app.add_handler(CommandHandler("perfil", cmd_perfil))
    app.add_handler(CommandHandler("avisar", cmd_avisar))
    app.add_handler(CommandHandler("avisos", cmd_avisos))
    app.add_handler(MessageHandler(filters.Document.ALL | filters.VIDEO | filters.AUDIO
                                   | filters.VOICE | filters.PHOTO, recibir_fichero))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, recibir_texto))
    app.add_handler(CallbackQueryHandler(cb_avisos, pattern=r"^av\|"))
    app.add_handler(CallbackQueryHandler(elegir))
    app.add_error_handler(error)
    destino = ("Download Station" if synology.cliente() else
               "qBittorrent" if C.QBIT_URL else C.RUTA)
    log.info("Bot iniciado. Torrents → %s | Archivos → %s | Tracker: %s | yt-dlp: %s",
             destino, C.RUTA_ARCHIVOS, ", ".join(C.TRACKERS) or "no", "sí" if analisis.yt_dlp else "no")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
