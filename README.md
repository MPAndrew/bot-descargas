# bot-descargas

Bot de Telegram en Docker para descargar en el NAS todo lo que le envíes. Basado en [tzinm/descargas-bcpt](https://github.com/tzinm/descargas-bcpt).

## Qué acepta

| Envías | Qué hace |
|---|---|
| Ficha de un tracker UNIT3D (`/torrents/12345`) | Descarga el .torrent con la API o la clave RSS y responde con carátula, uploader, tipo y enlace |
| Página "similares" (`/torrents/similar/1.12345`) | Muestra la carátula y un botón por versión (tipo, calidad, tamaño, seeders, uploader) |
| Cualquier web con torrents | Busca los .torrent y, si hay varios, pregunta con botones |
| Enlace directo a .torrent, magnet o hash | Lo añade |
| YouTube, X, Instagram, TikTok… | Descarga el vídeo con yt-dlp y pregunta la calidad |
| Enlace directo a un archivo | Lo descarga |
| Archivo enviado al bot (.torrent, .zip, vídeo…) | Lo guarda (límite de Telegram: 20 MB) |
| Fotos | Se ignoran; solo se procesan los enlaces del texto |

## Instalación

```bash
cp .env.example .env    # rellena token, usuario1, rsskey, api_token…
# edita las rutas de docker-compose.yml
docker compose up -d --build
```

En Portainer: crea un stack con el contenido de `docker-compose.yml` (sustituyendo `env_file` por las variables en la sección *Environment variables*).

## Variables

| Variable | Obligatoria | Función |
|---|---|---|
| `token` | sí | Token del bot (@BotFather) |
| `usuario1`, `usuario2`… | sí | IDs de Telegram con permiso (@myidbot) |
| `grupo1`, `grupo2`… | no | IDs de grupos con permiso |
| `rsskey` | no | Clave RSS de trackers UNIT3D: descarga sin iniciar sesión |
| `api_token` | no | Clave API de UNIT3D: fichas "similares", carátulas y datos |
| `cookies` | no | Cookie del navegador para otras webs con login |
| `qbit_url`, `qbit_user`, `qbit_pass` | no | Enviar a qBittorrent por su API en vez de a la carpeta |
| `guardar_magnet` | no | `no` para rechazar magnets |

## Volúmenes

- `/home/descargas`: carpeta caliente del cliente torrent.
- `/home/archivos`: vídeos y archivos.

## Notas

- El bot sale a internet con la IP del NAS; no lo metas en una VPN si el tracker restringe por IP.
- Registro del bot dentro del contenedor: `/tmp/bot.log`.
- Para actualizar yt-dlp: `docker compose build --no-cache`.
