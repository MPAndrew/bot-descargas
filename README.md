# bot-descargas

Bot de Telegram que centraliza las descargas de un NAS. Recibe enlaces, magnets, hashes o archivos por Telegram y los entrega al destino adecuado: la carpeta vigilada del cliente torrent (o su API) para torrents, y una carpeta de descargas para vídeos y archivos directos.

Pensado para NAS domésticos (Synology, OpenMediaVault, QNAP…) gestionados con Docker o Portainer. Incluye integración específica con trackers basados en **UNIT3D** (por ejemplo, HD-Olimpo), con selección de versiones por botones y fichas con carátula.

Proyecto derivado de [tzinm/descargas-bcpt](https://github.com/tzinm/descargas-bcpt).

---

## Índice

1. [Características](#características)
2. [Arquitectura](#arquitectura)
3. [Requisitos](#requisitos)
4. [Instalación](#instalación)
5. [Configuración](#configuración)
6. [Uso](#uso)
7. [Integración con trackers UNIT3D](#integración-con-trackers-unit3d)
8. [Seguridad](#seguridad)
9. [Operación y diagnóstico](#operación-y-diagnóstico)
10. [Limitaciones conocidas](#limitaciones-conocidas)
11. [Estructura del repositorio](#estructura-del-repositorio)

---

## Características

| Entrada | Comportamiento |
|---|---|
| Ficha UNIT3D `…/torrents/<id>` | Descarga el `.torrent` vía API o clave RSS. Responde con carátula, título, uploader, tipo y enlace. |
| Página de similares UNIT3D `…/torrents/similar/<cat>.<tmdb>` | Muestra la carátula y un botón por versión: tipo, resolución, tamaño, seeders, etiquetas (DV/HDR/Atmos) y uploader. |
| Página web genérica con torrents | Analiza los enlaces, descarga los candidatos y valida que sean `.torrent` reales. Si hay varios, ofrece botones ordenados por calidad. |
| Enlace directo a `.torrent` | Lo guarda. |
| Magnet o hash BTIH (40 hex / 32 base32) | Lo envía a qBittorrent o lo guarda como `.magnet`. |
| URL de YouTube, X, Instagram, TikTok, Vimeo… | Descarga con `yt-dlp` y pregunta la resolución o «solo audio (mp3)». |
| Enlace directo a cualquier archivo | Descarga en streaming a la carpeta de archivos. |
| Archivo enviado al bot | `.torrent` → torrents; `.zip` con torrents → extrae y añade; resto → carpeta de archivos. |
| Fotos (pósters) | Se ignoran; solo se procesan los enlaces del pie de foto. |
| Varios elementos en un mensaje | Se procesan todos, de forma independiente. |

Otras características:

- Control de acceso por lista blanca de usuarios y grupos de Telegram.
- Procesamiento concurrente: una descarga larga no bloquea el resto de mensajes.
- Detección de redirecciones a `magnet:` en las páginas.
- Respuesta robusta: si Telegram no permite editar el mensaje de progreso, envía uno nuevo.
- Nombres de archivo saneados y sin sobrescrituras (`nombre (1).ext`).

---

## Arquitectura

```
Telegram ──► bot.py (python-telegram-bot, polling)
                │
                ├─ extraer_elementos()    URLs, text_links, magnets, hashes
                │
                ├─ analizar(url)
                │    ├─ yt-dlp (extractor específico)  ──► elegir calidad
                │    ├─ UNIT3D similar  → API /api/torrents/filter ──► elegir versión
                │    ├─ UNIT3D ficha    → API /api/torrents/<id> │ RSS │ /torrents/download
                │    ├─ respuesta binaria  → .torrent │ archivo directo
                │    └─ HTML → buscar_enlaces() → validar candidatos → elegir
                │
                └─ destinos
                     ├─ $ruta           (/home/descargas)  .torrent / .magnet
                     ├─ qBittorrent API (opcional)
                     └─ $ruta_archivos  (/home/archivos)   vídeos y archivos
```

Decisiones de diseño:

- **Validación por contenido, no por extensión**: un archivo se considera torrent si es un diccionario bencode con clave `info`. Se extraen nombre y tamaño total para etiquetar las opciones.
- **Redirecciones manuales**: permiten capturar redirecciones a `magnet:` que `requests` no puede seguir.
- **Operaciones bloqueantes en hilos** (`asyncio.to_thread`) para no detener el bucle de eventos.
- **Las opciones pendientes se guardan en memoria** (`bot_data`). Al reiniciar el contenedor, los botones anteriores caducan.

---

## Requisitos

- Docker 20.10+ (o Portainer / Container Manager).
- Un bot de Telegram creado con [@BotFather](https://t.me/BotFather).
- El ID numérico de los usuarios autorizados (por ejemplo, con [@myidbot](https://t.me/myidbot)).
- Un cliente torrent con **carpeta vigilada** (Download Station, Transmission, Deluge, qBittorrent…) o qBittorrent con Web UI.
- Opcional: clave RSS y clave API de tu cuenta en un tracker UNIT3D.

Imagen base: `python:3.12-alpine` + `ffmpeg`. Arquitecturas soportadas: las de la imagen base (amd64, arm64, armv7).

---

## Instalación

### Docker Compose

```bash
git clone <url-de-este-repositorio> bot-descargas
cd bot-descargas
cp .env.example .env          # rellenar credenciales
nano docker-compose.yml       # ajustar las rutas de los volúmenes
docker compose up -d --build
```

### Portainer

1. **Images → Build a new image**: nombre `bot-descargas:latest`. Sube `Dockerfile` y `bot.py` (o usa este repositorio como origen).
2. **Stacks → Add stack**: pega `docker-compose.yml` y elimina la línea `build: .` y la línea `env_file`.
3. En **Environment variables**, añade las variables de la sección [Configuración](#configuración) y referencia cada una en `environment:` como `- token=${token}`.
4. **Deploy the stack**.

> En Synology, las rutas de los volúmenes deben existir antes del despliegue (`/volumeX/...`): Docker no las crea.

### Verificación

```bash
docker exec bot-descargas cat /tmp/bot.log
# … INFO - Bot iniciado. Torrents → /home/descargas | Archivos → /home/archivos | yt-dlp: sí
# … INFO - Application started
```

Abre el chat con tu bot, pulsa **Iniciar** y envía un enlace.

---

## Configuración

Toda la configuración se hace con variables de entorno.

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
| `rsskey` | Clave RSS del perfil. Permite descargar `/torrent/download/<id>.<rsskey>` sin sesión. |
| `api_token` | Clave API del perfil. Habilita las páginas de similares, las carátulas y los metadatos. |

### Otras webs y clientes

| Variable | Por defecto | Descripción |
|---|---|---|
| `cookies` | — | Cabecera `Cookie` para webs que requieren sesión. |
| `user_agent` | Chrome | User-Agent de las peticiones HTTP. |
| `qbit_url` | — | URL de la Web UI de qBittorrent. Si se define, torrents y magnets se envían por API en lugar de a la carpeta. |
| `qbit_user` / `qbit_pass` | — | Credenciales de la Web UI de qBittorrent. |
| `guardar_magnet` | `si` | `no` para rechazar magnets cuando no se usa `qbit_url`. |
| `ruta` | `/home/descargas` | Ruta interna de destino de torrents. |
| `ruta_archivos` | `/home/archivos` | Ruta interna de destino de vídeos y archivos. |
| `TZ` | — | Zona horaria de los registros. |

### Volúmenes

| Ruta en el contenedor | Uso |
|---|---|
| `/home/descargas` | Carpeta vigilada del cliente torrent (`.torrent`, `.magnet`). |
| `/home/archivos` | Vídeos de yt-dlp, descargas directas y archivos recibidos. |

---

## Uso

Envía al bot cualquiera de estas entradas, solas o combinadas en un mismo mensaje:

```
https://tracker.example/torrents/80338
https://tracker.example/torrents/similar/1.1283515
https://www.youtube.com/watch?v=XXXXXXXXXXX
magnet:?xt=urn:btih:…
0123456789abcdef0123456789abcdef01234567
```

También puedes reenviar un mensaje con formato de ficha (título, uploader, tipo, enlace) o un póster con el enlace en el pie: el bot extrae el enlace y descarta la imagen.

Flujo de respuesta:

1. `🔎 Procesando…`
2. Uno de estos resultados:
   - **Resultado directo**: ficha con carátula y `✅ Añadido a descargas`, o `✅ <nombre>`.
   - **Selección**: carátula o pregunta con botones, más **Todos** y **Cancelar**. Al elegir, los botones desaparecen y el resultado se añade bajo la ficha.
   - **Error**: `⚠️ <motivo>`.

---

## Integración con trackers UNIT3D

| Endpoint | Uso |
|---|---|
| `GET /api/torrents/<id>` | Metadatos: nombre, categoría, tipo, resolución, tamaño, uploader, `meta.poster`, `download_link`. |
| `GET /api/torrents/filter?tmdbId=<tmdb>&categories[]=<cat>&perPage=100` | Versiones de un mismo título (página de similares). |
| `GET /torrent/download/<id>.<rsskey>` | Descarga del `.torrent` sin sesión. |
| `GET /torrents/download/<id>` | Descarga con sesión (requiere `cookies`). |

Orden de resolución para `/torrents/<id>`: API (si hay `api_token`), luego RSS (si hay `rsskey`) y por último descarga con sesión.

La autenticación de la API usa `Authorization: Bearer <api_token>`. Las carátulas se piden a TMDB en tamaño `w500`.

> **IP**: el bot hace las peticiones desde el NAS. Si el tracker restringe el acceso a una IP, no enrutes este contenedor por una VPN distinta de la que usas habitualmente.

---

## Seguridad

- **Credenciales fuera del código y del repositorio**: se definen solo como variables de entorno (`.env`, ignorado por git, o las variables del stack en Portainer).
- **Lista blanca**: el bot solo responde a los IDs configurados. Al resto les contesta que no tienen permiso.
- **Registros**: la clave RSS se enmascara en el registro (`.***`).
- **Escrituras limitadas**: los nombres de archivo se sanean (sin separadores de ruta ni caracteres de control) y nunca se escribe fuera de los volúmenes.
- **Tamaño acotado**: el análisis de un `.torrent` lee como máximo 10 MiB.
- Si una clave se expone, regenérala en el servicio correspondiente (@BotFather `/revoke`, perfil del tracker) y actualiza la variable.

---

## Operación y diagnóstico

| Tarea | Comando |
|---|---|
| Ver el registro | `docker exec bot-descargas cat /tmp/bot.log` |
| Reiniciar | `docker restart bot-descargas` |
| Actualizar yt-dlp y dependencias | `docker compose build --no-cache && docker compose up -d` |
| Comprobar las variables (sin mostrar valores) | `docker exec bot-descargas sh -c 'env \| cut -d= -f1'` |

Problemas frecuentes:

| Síntoma | Causa probable |
|---|---|
| El bot no responde | Otro proceso usa el mismo token (error 409 de Telegram). Detén la instancia anterior. |
| `⚠️ … error 401/403` en el tracker | `rsskey` o `api_token` incorrectos o revocados. |
| La página de similares no muestra opciones | Falta `api_token`. |
| El `.torrent` desaparece de la carpeta | Comportamiento normal: el cliente torrent lo importa y lo borra. |
| Los magnets no se descargan | El cliente no lee `.magnet` desde la carpeta (Transmission, Deluge). Usa `qbit_url`. |
| Error al montar un volumen en Synology | La carpeta del host no existe. Créala antes de desplegar. |

---

## Limitaciones conocidas

- Telegram limita a **20 MB** los archivos que un bot puede descargar. Para archivos mayores, envía el enlace.
- Las opciones pendientes de elegir se pierden al reiniciar el contenedor.
- La detección genérica de torrents en páginas HTML es heurística (enlaces con `download`, `torrent`, `descarga`…). Webs con descargas generadas por JavaScript pueden necesitar soporte específico.
- yt-dlp depende de los cambios de cada plataforma. Reconstruye la imagen periódicamente.

---

## Estructura del repositorio

```
.
├── bot.py               # Aplicación (un solo módulo)
├── Dockerfile           # Imagen python:3.12-alpine + ffmpeg
├── docker-compose.yml   # Despliegue de referencia
├── .env.example         # Plantilla de variables (sin datos reales)
├── .gitignore           # Excluye .env y cachés
└── README.md
```

Dependencias de Python: `python-telegram-bot 21.x`, `requests`, `beautifulsoup4`, `yt-dlp[default]`.

---

## Créditos y contribuciones

- **MPAndrew**: contribuciones al proyecto.
- **AlbaAsca**: contribuciones al proyecto.
- **tzinm**: proyecto original [descargas-bcpt](https://github.com/tzinm/descargas-bcpt), base de este bot.
