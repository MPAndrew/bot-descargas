# bot-descargas

Bot de Telegram que centraliza las descargas de un NAS. Recibe enlaces, magnets, hashes, búsquedas o archivos por Telegram y los entrega al destino adecuado: **Download Station** (por API), qBittorrent o una carpeta vigilada para los torrents, y una carpeta de descargas para vídeos y archivos directos.

Pensado para NAS domésticos (Synology, OpenMediaVault, QNAP…) gestionados con Docker o Portainer. Incluye integración específica con trackers basados en **UNIT3D** (por ejemplo, HD-Olimpo): búsquedas, selección de versiones con botones, fichas con carátula y marcas de freeleech.

Proyecto derivado de [tzinm/descargas-bcpt](https://github.com/tzinm/descargas-bcpt).

---

## Índice

1. [Características](#características)
2. [Arquitectura](#arquitectura)
3. [Requisitos](#requisitos)
4. [Instalación](#instalación)
5. [Configuración](#configuración)
6. [Download Station](#download-station)
7. [Uso](#uso)
8. [Integración con trackers UNIT3D](#integración-con-trackers-unit3d)
9. [Seguridad](#seguridad)
10. [Operación y diagnóstico](#operación-y-diagnóstico)
11. [Actualizar desde la versión anterior](#actualizar-desde-la-versión-anterior)
12. [Limitaciones conocidas](#limitaciones-conocidas)
13. [Desarrollo y tests](#desarrollo-y-tests)
14. [Estructura del repositorio](#estructura-del-repositorio)

---

## Características

| Entrada | Comportamiento |
|---|---|
| `/buscar Dune 2160p` o solo el título (en privado) | Busca en el tracker por la API. Un botón por versión con resolución, tamaño, seeders y marcas (🆓 freeleech, ×2 doble subida, DV/HDR/Atmos). Admite `S03E02`, `S03` o `temporada 3`. |
| `/avisar Dune 2160p` | Revisa el tracker cada 30 minutos y te avisa cuando aparece una versión **nueva**, con botón para descargarla. Añade `free` para que solo avise si está en freeleech. `/avisos` para verlos y borrarlos. |
| `/perfil` | Tu cuenta en el tracker: subido, bajado, ratio, buffer, seeding, bonus y H&R. |
| Enlace de IMDb o TMDB, o `tt1234567` suelto | Muestra las versiones de ese título que hay en el tracker. |
| Ficha UNIT3D `…/torrents/<id>` | Descarga el `.torrent` vía API o clave RSS. Responde con carátula, título, uploader, tipo y enlace. |
| Página de similares UNIT3D `…/torrents/similar/<cat>.<tmdb>` | Muestra la carátula y un botón por versión. |
| Página web genérica con torrents | Analiza los enlaces, prueba los candidatos en paralelo y valida que sean `.torrent` reales. Si hay varios, ofrece botones ordenados por calidad. |
| Enlace directo a `.torrent` | Lo entrega al cliente torrent. |
| Magnet o hash BTIH (40 hex / 32 base32) | Lo envía a Download Station o qBittorrent por API (o lo guarda como `.magnet`). |
| URL de YouTube, X, Instagram, TikTok, Vimeo… | Descarga con `yt-dlp` y pregunta la resolución o «solo audio (mp3)». |
| Enlace directo a cualquier archivo | Descarga en streaming a la carpeta de archivos, comprobando antes el tamaño y el espacio libre. |
| Archivo enviado al bot | `.torrent` → torrents; `.zip` con torrents → extrae y añade; resto → carpeta de archivos. |
| Fotos (pósters) | Se ignoran; solo se procesan los enlaces del pie de foto. |
| Varios elementos en un mensaje | Se procesan todos, de forma independiente. |

Comandos: `/buscar`, `/avisar`, `/avisos`, `/perfil`, `/estado` (descargas en curso en Download Station), `/ayuda` (o `/start`).

Otras características:

- **Download Station por API**: carpeta de destino según sea película o serie, aviso por Telegram cuando termina la descarga y errores claros («la tarea ya existe», «la carpeta de destino no existe»…).
- **Las claves del tracker solo viajan a tu tracker**: `api_token`, `rsskey` y `cookies` se envían únicamente a los dominios de `tracker_url`.
- Registro sin claves, con rotación, en el volumen `/config`.
- Control de acceso por lista blanca de usuarios y grupos. En grupos no contesta a quien no tiene permiso.
- Procesamiento concurrente: una descarga larga no bloquea el resto de mensajes.
- Los botones caducan a la hora; «📥 Todos» informa de cada resultado aunque alguno falle.
- Puede ejecutarse sin root (`PUID`/`PGID`), para que los archivos queden a tu nombre en el NAS.

---

## Arquitectura

```
Telegram ──► bot.py (python-telegram-bot, polling)
                │
                ├─ extraer_elementos()       URLs, text_links, magnets, hashes, tt…
                │
                ├─ analisis.analizar(url)
                │    ├─ IMDb / TMDB         → unit3d: /api/torrents/filter?imdbId|tmdbId ──► elegir versión
                │    ├─ yt-dlp (extractor específico)                               ──► elegir calidad
                │    ├─ UNIT3D similares    → /api/torrents/filter               ──► elegir versión
                │    ├─ UNIT3D ficha        → /api/torrents/<id> │ RSS │ /torrents/download
                │    ├─ respuesta binaria   → .torrent │ archivo directo
                │    └─ HTML → buscar_enlaces() → validar candidatos → elegir
                │
                ├─ /buscar → unit3d.buscar()  (solo dominios de tracker_url)
                ├─ /perfil → unit3d.perfil()  (/api/user)
                ├─ /avisar → avisos.json ──► revisión periódica ──► mensaje con botones
                │
                └─ destinos
                     ├─ Download Station API  (synology.py)  ──► seguimiento → aviso al terminar
                     ├─ qBittorrent API       (opcional)
                     ├─ $ruta           (/home/descargas)  .torrent / .magnet
                     └─ $ruta_archivos  (/home/archivos)   vídeos y archivos
```

Decisiones de diseño:

- **Validación por contenido, no por extensión**: un archivo se considera torrent si es un diccionario bencode con clave `info`.
- **Redirecciones manuales**: permiten capturar redirecciones a `magnet:` y decidir en cada salto si se envían las cookies.
- **Operaciones bloqueantes en hilos** (16 como máximo) para no detener el bucle de eventos.
- **Las opciones pendientes se guardan en memoria** con caducidad de una hora. Las descargas que hay que avisar se guardan en `/config/seguimiento.json` y sobreviven a los reinicios.

---

## Requisitos

- Docker 20.10+ (o Portainer / Container Manager).
- Un bot de Telegram creado con [@BotFather](https://t.me/BotFather).
- El ID numérico de los usuarios autorizados (por ejemplo, con [@myidbot](https://t.me/myidbot)).
- Un cliente torrent: **Download Station** (recomendado, por API), qBittorrent con Web UI, o cualquier cliente con **carpeta vigilada**.
- Opcional: clave RSS y clave API de tu cuenta en un tracker UNIT3D.

Imagen base: `python:3.12-alpine` + `ffmpeg`. La imagen publicada en `ghcr.io` es para **amd64** (Synology Intel/AMD) y **arm64**; para otras arquitecturas (armv7), constrúyela en el propio NAS.

---

## Instalación

El mismo `docker-compose.yml` sirve para la terminal y para Portainer. Todos los valores (credenciales y carpetas) salen de variables, así que no hace falta editarlo.

### Portainer (recomendado en Synology)

El Docker de Synology no incluye `git`, así que **no funciona** poner `build: https://github.com/...` en un stack. Usa un stack de tipo *Repository*, que descarga el código con el git integrado de Portainer:

1. **Stacks → Add stack** → **Repository**.
2. **Repository URL**: `https://github.com/MPAndrew/bot-descargas` (o tu fork). **Repository reference**: `refs/heads/main` (o la rama que quieras). **Compose path**: `docker-compose.yml`.
3. En **Environment variables** añade como mínimo:

   | name | value |
   |---|---|
   | `token` | token de BotFather |
   | `usuario1` | tu ID de Telegram |
   | `carpeta_vigilada` | carpeta vigilada del cliente torrent, p. ej. `/volume1/downloads/watch` |
   | `carpeta_descargas` | p. ej. `/volume1/video/Bot` |
   | `carpeta_config` | p. ej. `/volume1/docker/bot-descargas/config` |
   | `tracker_url`, `rsskey`, `api_token` | si usas un tracker UNIT3D |

   Cualquier otra variable de [Configuración](#configuración) se añade igual.
4. **Deploy the stack**. Para actualizar más adelante: **Pull and redeploy** (sin «Re-pull image»).

> En Synology, las carpetas deben existir antes del despliegue: Docker no las crea.

### Imagen ya construida (para un stack que ya tienes)

Cada vez que se suben cambios, GitHub Actions pasa los tests, construye la imagen (amd64 y arm64) y la publica en GitHub Packages:

| Rama | Imagen |
|---|---|
| `main` | `ghcr.io/mpandrew/bot-descargas:latest` |
| otra rama | `ghcr.io/mpandrew/bot-descargas:<nombre-de-la-rama>` |

> Si aparece `manifest unknown`, esa etiqueta todavía no existe: `latest` solo se publica después de la primera subida a `main` con este flujo. Comprueba las etiquetas disponibles en *Packages → bot-descargas* de GitHub.

Así puedes añadir el bot a un stack existente sin construir nada en el NAS:

```yaml
  bot-descargas:
    image: ghcr.io/mpandrew/bot-descargas:latest
    container_name: bot-descargas
    restart: unless-stopped
    environment:
      - token=${token}
      - usuario1=${usuario1}
      - tracker_url=${tracker_url}
      - rsskey=${rsskey}
      - api_token=${api_token}
    volumes:
      - /volume1/RUTA/CARPETA_VIGILADA:/home/descargas
      - /volume1/RUTA/DESCARGAS:/home/archivos
      - /volume1/docker/bot-descargas/config:/config
```

Para actualizar, en Portainer: **Update the stack** con **Re-pull image** activado.

La imagen tiene que ser **pública** (en GitHub: *Packages → bot-descargas → Package settings → Change visibility → Public*). Si prefieres mantenerla privada, añade en Portainer un registro `ghcr.io` (*Registries → Add registry → Custom registry*) con tu usuario de GitHub y un token *classic* con solo el permiso `read:packages`; la contraseña de la cuenta no sirve.

### Contenedor suelto por SSH (sin compose)

Útil para probar sin tocar ningún stack. Como root (`sudo -i`):

```bash
mkdir -p /volume1/docker/bot-descargas/config
cd /volume1/docker/bot-descargas
vi bot.env            # variables, una por línea y SIN comillas:
                      #   token=…  usuario1=…  tracker_url=https://hd-olimpo.club  rsskey=…  api_token=…
                      #   TZ=Europe/Madrid  PUID=1026  PGID=100   (PUID/PGID: ver «id TU_USUARIO»)
chmod 600 bot.env

docker pull ghcr.io/mpandrew/bot-descargas:latest
docker run -d \
  --name bot-descargas \
  --restart unless-stopped \
  --env-file /volume1/docker/bot-descargas/bot.env \
  -v /volume1/RUTA/CARPETA_VIGILADA:/home/descargas \
  -v /volume1/RUTA/DESCARGAS:/home/archivos \
  -v /volume1/docker/bot-descargas/config:/config \
  ghcr.io/mpandrew/bot-descargas:latest
```

Para actualizar: `docker pull` de la misma imagen, `docker rm -f bot-descargas` y otra vez el `docker run`.

> Si ya tienes otro bot con el mismo token funcionando, páralo antes (`docker stop NOMBRE`): dos instancias con el mismo token no pueden funcionar a la vez.

### Docker Compose (terminal, construyendo la imagen)

```bash
git clone https://github.com/MPAndrew/bot-descargas bot-descargas
cd bot-descargas
cp .env.example .env          # rellenar credenciales y carpetas
docker compose up -d --build
```

### Verificación

```bash
docker logs bot-descargas
# … INFO - bot - Bot iniciado. Torrents → Download Station | Archivos → /home/archivos | Tracker: https://hd-olimpo.club | yt-dlp: sí
```

---

## Configuración

Toda la configuración se hace con variables de entorno. Hay una plantilla en [`.env.example`](.env.example).

### Obligatorias

| Variable | Descripción |
|---|---|
| `token` | Token del bot de Telegram. |
| `usuario1` | ID de Telegram autorizado. Se pueden añadir `usuario2`, `usuario3`…, siempre correlativos. |

### Grupos

| Variable | Descripción |
|---|---|
| `grupo1`, `grupo2`… | ID de grupos autorizados (negativos, `-100…`). Requiere desactivar el modo privacidad del bot en @BotFather (`/setprivacy` → *Disable*). |

### Trackers UNIT3D

| Variable | Descripción |
|---|---|
| `tracker_url` | URL del tracker, p. ej. `https://hd-olimpo.club`. Admite varios separados por comas. **Sin ella no se usan `api_token`, `rsskey` ni `cookies`.** |
| `rsskey` | Clave RSS del perfil. Permite descargar `/torrent/download/<id>.<rsskey>` sin sesión. |
| `api_token` | Clave API del perfil. Habilita `/buscar`, `/avisar`, `/perfil`, IMDb/TMDB, las páginas de similares, las carátulas y los metadatos. |
| `avisos_intervalo` | Cada cuántos segundos se revisan los avisos de `/avisar`. Por defecto `1800` (30 min); mínimo `600`. |

### Download Station

| Variable | Por defecto | Descripción |
|---|---|---|
| `ds_url` | — | URL de DSM, p. ej. `http://192.168.1.10:5000`. Si se define, torrents y magnets van por API. |
| `ds_user` / `ds_pass` | — | Usuario de DSM para el bot (ver [Download Station](#download-station)). |
| `ds_destino` | (la de Download Station) | Carpeta por defecto, como `carpeta_compartida/subcarpeta`, sin `/volume1`. |
| `ds_destino_peliculas` | `ds_destino` | Carpeta para películas. |
| `ds_destino_series` | `ds_destino` | Carpeta para series (por categoría del tracker o por `S01E02` en el nombre). |
| `ds_avisar` | `si` | Avisar por Telegram cuando termina una descarga. |
| `ds_intervalo` | `300` | Cada cuántos segundos se revisan las descargas (mínimo 60). |
| `ds_verificar_ssl` | `si` | `no` si usas `https` con el certificado autofirmado del NAS. |

### Otras webs y clientes

| Variable | Por defecto | Descripción |
|---|---|---|
| `cookies` | — | Cabecera `Cookie` para el tracker (si hace falta sesión). |
| `cookies_dominios` | — | Otros dominios que también deben recibir las `cookies`, separados por comas. |
| `user_agent` | Chrome | User-Agent de las peticiones HTTP. |
| `qbit_url` | — | URL de la Web UI de qBittorrent (si no usas Download Station). |
| `qbit_user` / `qbit_pass` | — | Credenciales de la Web UI de qBittorrent. |
| `guardar_magnet` | `si` | `no` para rechazar magnets cuando no hay cliente por API. |
| `max_descarga_gb` | `50` | Tamaño máximo de una descarga directa o de yt-dlp. `0` = sin límite. |
| `PUID` / `PGID` | — | Usuario y grupo con los que se ejecuta el bot (en Synology, p. ej. `1026` y `100`). Si solo pones `PUID`, el grupo será el mismo número (nunca root). |
| `ruta` | `/home/descargas` | Ruta interna de destino de torrents (carpeta vigilada). |
| `ruta_archivos` | `/home/archivos` | Ruta interna de destino de vídeos y archivos. |
| `ruta_config` | `/config` | Registro y estado persistente. |
| `TZ` | — | Zona horaria de los registros. |

### Solo para el `docker-compose.yml`

Estas variables no las lee el bot: el compose las usa para montar los volúmenes y nombrar el contenedor.

| Variable | Por defecto | Descripción |
|---|---|---|
| `carpeta_vigilada` | — (obligatoria) | Carpeta del NAS montada en `/home/descargas`. |
| `carpeta_descargas` | — (obligatoria) | Carpeta del NAS montada en `/home/archivos`. |
| `carpeta_config` | — (obligatoria) | Carpeta del NAS montada en `/config`. |
| `nombre_contenedor` | `bot-descargas` | Nombre del contenedor (útil para probar junto a otro). |

Prioridad para los torrents: Download Station (`ds_url`) → qBittorrent (`qbit_url`) → carpeta vigilada (`ruta`).

### Volúmenes

| Ruta en el contenedor | Uso |
|---|---|
| `/home/descargas` | Carpeta vigilada del cliente torrent (solo si no usas una API). |
| `/home/archivos` | Vídeos de yt-dlp, descargas directas y archivos recibidos. |
| `/config` | `bot.log` (con rotación), `avisos.json` (alertas de `/avisar`) y `seguimiento.json` (descargas pendientes de aviso). |

En el compose, la carpeta del NAS de cada volumen se indica con `carpeta_vigilada`, `carpeta_descargas` y `carpeta_config`. Con `docker run` o en un stack propio, se ponen directamente en `-v` / `volumes:`.

---

## Download Station

La carpeta vigilada de Download Station solo importa archivos `.torrent` y `.nzb`: **los magnets guardados como `.magnet` no se descargan nunca**. Con la API se añaden directamente, se puede elegir la carpeta según el tipo y el bot avisa al terminar.

1. **Crea un usuario para el bot** en *Panel de control → Usuario y grupo*: por ejemplo `bot-descargas`, sin grupo de administradores y **sin verificación en dos pasos**.
2. En *Permisos*, dale lectura/escritura en las carpetas de destino (p. ej. `video`).
3. En *Aplicaciones*, permite solo **Download Station**.
4. Configura `ds_url`, `ds_user`, `ds_pass` y, si quieres, `ds_destino_peliculas` y `ds_destino_series` (p. ej. `video/Películas` y `video/Series`). Las carpetas deben existir.
5. Reinicia el contenedor y envía `/estado` al bot para comprobar la conexión.

Detalles técnicos: las tareas se crean con `SYNO.DownloadStation2.Task` (la API que usa DSM 7, también usada por Sonarr y Radarr) y, si no existe (DSM 6), con `SYNO.DownloadStation.Task`. El listado de tareas usa la API v1 documentada.

---

## Uso

Envía al bot cualquiera de estas entradas, solas o combinadas en un mismo mensaje:

```
/buscar Dune Part Two 2160p
/buscar The Bear S03E02
https://www.imdb.com/title/tt15239678/
https://tracker.example/torrents/80338
https://tracker.example/torrents/similar/1.1283515
https://www.youtube.com/watch?v=XXXXXXXXXXX
magnet:?xt=urn:btih:…
0123456789abcdef0123456789abcdef01234567
```

En privado, si escribes solo un título (sin enlaces), el bot lo busca en el tracker.

**Avisos.** `/avisar The Bear S04 2160p` guarda la búsqueda y marca como vistas las versiones que ya existen. Cada 30 minutos vuelve a buscar y, si hay alguna nueva, te manda un mensaje con un botón 📥 por versión y otro 🔕 para dejar de avisar. Con `free` (`/avisar Dune 2160p free`) solo avisa de versiones en freeleech, también si una que ya existía pasa a estarlo. `/avisos` muestra tus avisos; pulsa uno para borrarlo. Máximo 20 por chat.

También puedes reenviar un mensaje con formato de ficha (título, uploader, tipo, enlace) o un póster con el enlace en el pie: el bot extrae el enlace y descarta la imagen.

Flujo de respuesta:

1. `🔎 Procesando…`
2. Uno de estos resultados:
   - **Resultado directo**: ficha con carátula y `✅ <título> → Download Station (video/Películas)`, o `✅ <nombre>`.
   - **Selección**: carátula o pregunta con botones, más **Todos** y **Cancelar**. Al elegir, los botones desaparecen y el resultado se añade bajo la ficha.
   - **Error**: `⚠️ <motivo>`.
3. Con Download Station y `ds_avisar=si`: `✅ Descarga terminada: <título> (58.00 GiB)` cuando acaba.

Leyenda de los botones del tracker: `🆓` freeleech (o `🆓50%` parcial), `×2` doble subida, `🏠` interno, `💀 0↑` sin seeders (van al final).

---

## Integración con trackers UNIT3D

| Endpoint | Uso |
|---|---|
| `GET /api/torrents/<id>` | Metadatos: nombre, categoría, tipo, resolución, tamaño, uploader, freeleech, `meta.poster`, `download_link`. |
| `GET /api/torrents/filter?tmdbId=…&categories[]=…` | Versiones de un mismo título (página de similares y enlaces de TMDB). |
| `GET /api/torrents/filter?imdbId=…` | Enlaces de IMDb. |
| `GET /api/torrents/filter?name=…&seasonNumber=…&episodeNumber=…` | `/buscar` y `/avisar` (este último pide los más recientes primero, si el tracker lo admite). |
| `GET /api/user` | `/perfil`. |
| `GET /torrent/download/<id>.<rsskey>` | Descarga del `.torrent` sin sesión. |
| `GET /torrents/download/<id>` | Descarga con sesión (requiere `cookies`). |

Orden de resolución para `/torrents/<id>`: API (si hay `api_token`), luego RSS (si hay `rsskey`) y por último descarga con sesión. Todo ello solo si el dominio está en `tracker_url`.

La autenticación de la API usa `Authorization: Bearer <api_token>` (y `api_token` en la query, que algunos UNIT3D necesitan). Las carátulas se piden a TMDB en tamaño `w500`.

> **IP**: el bot hace las peticiones desde el NAS. Si el tracker restringe el acceso a una IP, no enrutes este contenedor por una VPN distinta de la que usas habitualmente.

---

## Seguridad

- **Credenciales fuera del código y del repositorio**: se definen solo como variables de entorno (`.env`, ignorado por git, o las variables del stack en Portainer).
- **Claves acotadas por dominio**: `api_token`, `rsskey` y `cookies` solo se envían a `tracker_url` (y las cookies, además, a `cookies_dominios`). Un enlace de otra web con forma `/torrents/123` no recibe nada. Las redirecciones se revisan salto a salto.
- **Lista blanca**: el bot solo responde a los IDs configurados. En privado contesta que no hay permiso; en grupos, nada.
- **Registros y mensajes sin claves**: se ocultan el token del bot, `api_token`, `rsskey`, `cookies`, contraseñas de DSM/qBittorrent y cualquier `rsskey` que aparezca en una URL.
- **Escrituras limitadas**: los nombres de archivo se sanean (sin separadores de ruta, `..` ni caracteres de control) y nunca se escribe fuera de los volúmenes.
- **Tamaños acotados**: un `.torrent` se lee como máximo hasta 10 MiB; las descargas directas, hasta `max_descarga_gb` y siempre dejando 2 GiB libres.
- **Download Station**: usa un usuario dedicado, sin privilegios de administrador.
- Si una clave se expone, regenérala en el servicio correspondiente (@BotFather `/revoke`, perfil del tracker, DSM) y actualiza la variable.

---

## Operación y diagnóstico

| Tarea | Comando |
|---|---|
| Ver el registro | `docker logs bot-descargas` o `/config/bot.log` |
| Reiniciar | `docker restart bot-descargas` |
| Actualizar (imagen publicada) | Portainer: *Update the stack* con *Re-pull image*. SSH: `docker pull …` + `docker rm -f` + `docker run` |
| Actualizar (construida en el NAS) | `docker compose build --no-cache && docker compose up -d` |
| Comprobar las variables (sin mostrar valores) | `docker exec bot-descargas sh -c 'env \| cut -d= -f1'` |

Problemas frecuentes:

| Síntoma | Causa probable |
|---|---|
| El bot no responde | Otro proceso usa el mismo token (error 409 de Telegram). Detén la instancia anterior. |
| Aviso en el registro: «Hay api_token/rsskey pero no tracker_url» | Falta `tracker_url`: añádelo (ver [Actualizar](#actualizar-desde-la-versión-anterior)). |
| `⚠️ El tracker ha rechazado el api_token` | `api_token` incorrecto o revocado. |
| `⚠️ Download Station: usuario o contraseña incorrectos` | Revisa `ds_user`/`ds_pass`. |
| `⚠️ Download Station: la cuenta tiene verificación en dos pasos` | Usa un usuario sin 2FA para el bot. |
| `⚠️ Download Station: la carpeta de destino no existe` | `ds_destino…` mal escrito: es `carpeta_compartida/subcarpeta`, sin `/volume1`. |
| `⚠️ Download Station: no hay permiso sobre la carpeta de destino` | Da lectura/escritura al usuario del bot en esa carpeta. |
| La página de similares no muestra opciones | Falta `api_token` o `tracker_url`. |
| El `.torrent` desaparece de la carpeta | Comportamiento normal: el cliente torrent lo importa y lo borra. |
| Los magnets no se descargan | La carpeta vigilada no lee `.magnet` (Download Station, Transmission, Deluge). Usa `ds_url` o `qbit_url`. |
| Error al montar un volumen en Synology | La carpeta del host no existe. Créala antes de desplegar. |
| `exec: "git": executable file not found` | Has puesto `build: https://github.com/…` en un stack: el Docker de Synology no trae git. Usa un stack *Repository* o la imagen publicada. |
| `pull access denied for bot-descargas` | Portainer intenta descargar una imagen que hay que construir: desactiva *Re-pull image* o usa `pull_policy: build`. |
| `manifest unknown` al descargar de `ghcr.io` | Esa etiqueta no existe (nombre mal escrito, o `latest` antes de publicar `main`). |
| `denied` / `unauthorized` al descargar de `ghcr.io` | La imagen publicada no es pública todavía (ver [Imagen ya construida](#imagen-ya-construida-para-un-stack-que-ya-tienes)). |
| `Permission denied` al guardar archivos | El usuario de `PUID`/`PGID` no puede escribir en esa carpeta: dale permisos en DSM o quita `PUID`/`PGID`. |

---

## Actualizar desde la versión anterior

1. **Añade `tracker_url`** (p. ej. `tracker_url=https://hd-olimpo.club`). Sin ella, el bot ya no envía `api_token`, `rsskey` ni `cookies` a ningún sitio.
2. Añade el volumen `/config` (registro y avisos): variable `carpeta_config`. El registro ya no está en `/tmp/bot.log`.
3. El `docker-compose.yml` ahora toma las carpetas de `carpeta_vigilada`, `carpeta_descargas` y `carpeta_config`.
4. Si usas Download Station, configura `ds_url`, `ds_user` y `ds_pass` (ver [Download Station](#download-station)).
5. Usa la imagen publicada (`ghcr.io/mpandrew/bot-descargas`) o reconstruye la tuya: ahora el bot son varios archivos `.py` y requiere `python-telegram-bot[job-queue]`.

---

## Limitaciones conocidas

- Telegram limita a **20 MB** los archivos que un bot puede descargar. Para archivos mayores, envía el enlace.
- Las opciones pendientes de elegir se pierden al reiniciar el contenedor (los avisos no: se guardan en `/config`). Los botones de un aviso duran 7 días; después, usa `/buscar`.
- La detección genérica de torrents en páginas HTML es heurística (enlaces con `download`, `torrent`, `descarga`…). Webs con descargas generadas por JavaScript pueden necesitar soporte específico.
- `SYNO.DownloadStation2.Task` no está documentada por Synology; si una actualización de DSM la cambia, puede requerir ajustes.
- Los nombres de algunos campos de la API (freeleech, doble subida) pueden variar entre versiones de UNIT3D; si no aparecen las marcas, revisa el registro.
- yt-dlp depende de los cambios de cada plataforma. Reconstruye la imagen periódicamente.

---

## Desarrollo y tests

Los tests usan respuestas simuladas del tracker y de DSM, sin conexión a Internet ni a Telegram. GitHub Actions los ejecuta en cada subida y no publica la imagen si alguno falla:

```bash
pip install -r requirements.txt pytest
python -m pytest -q tests
```

---

## Estructura del repositorio

```
.
├── bot.py               # Telegram: comandos, mensajes, botones y avisos
├── analisis.py          # Qué hacer con cada enlace (tracker, torrent, vídeo, archivo, web)
├── unit3d.py            # API de UNIT3D: búsquedas, versiones, fichas
├── synology.py          # API de Download Station
├── destinos.py          # Entrega a Download Station / qBittorrent / carpetas
├── seguimiento.py       # Descargas pendientes de aviso (persistente)
├── avisos.py            # Alertas de /avisar (persistente)
├── red.py               # HTTP: cookies por dominio, redirecciones, lecturas acotadas
├── utilidades.py        # bencode, nombres, calidad, ocultar claves
├── config.py            # Variables de entorno
├── tests/               # pytest con respuestas simuladas
├── .github/workflows/
│   └── imagen.yml       # Tests + imagen en ghcr.io en cada subida
├── requirements.txt
├── Dockerfile           # Imagen python:3.12-alpine + ffmpeg
├── .dockerignore
├── docker-compose.yml   # Despliegue (Portainer Repository o terminal)
├── .env.example         # Plantilla de variables (sin datos reales)
└── README.md
```

Dependencias de Python: `python-telegram-bot[job-queue] 21.x`, `requests`, `beautifulsoup4`, `yt-dlp[default]`.

---

## Créditos y contribuciones

- **loscorrales**: contribuciones al proyecto.
- **MPAndrew**: contribuciones al proyecto.
- **AlbaAsca**: contribuciones al proyecto.
- **tzinm**: proyecto original [descargas-bcpt](https://github.com/tzinm/descargas-bcpt), base de este bot.

