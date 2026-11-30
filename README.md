# Pawibook 🐾

Red social para mascotas: perfiles, amigos, búsqueda, pareja, adopciones de refugios, calendario con alertas, mapa, perdidos y encontrados, restaurantes pet friendly y el asistente **Pawi**.

Son **dos portales con una sola cuenta**, como Uber y Uber Driver:

| Portal | Para quién | Dirección |
|---|---|---|
| **Pawibook** | Familias con mascotas | `pawibook.com` · local `http://localhost:8001` |
| **Pawibook Negocios** | Veterinarias, tiendas, refugios, peluquerías, restaurantes… | `business.pawibook.com` · local `http://business.localhost:8001` |

Negocios tiene su panel con estadísticas, el perfil del negocio (con su ubicación en el mapa), sus publicaciones (y respuestas a comentarios), el catálogo de productos y servicios, los anuncios y, para refugios, centros de adopción y ONG, las mascotas en adopción y las solicitudes de las familias. Los portales se enlazan entre sí y al pasar de uno a otro la sesión se mantiene. Con un solo dominio (por ejemplo el gratuito de ngrok) Negocios se publica en `/business` del mismo enlace.

FastAPI + SQLite + Jinja2, sin paso de compilación. Corre en una PC y se publica con ngrok.

## Ejecutar

1. Instala Python 3.11 o superior.
2. Copia `.env.example` como `.env` y completa lo que uses (OpenAI para Pawi, Resend para correos).
3. Doble clic en `iniciar_local.bat` (http://localhost:8001 y http://business.localhost:8001) o en `iniciar_ngrok.bat` (enlace público https; Negocios en `/business`).

La primera vez instala las dependencias de `requirements.txt` y crea la base `pawibook.db` con una cuenta administradora (`credenciales_admin.txt`) y datos de demostración (`PAWIBOOK_DEMO=1`).

### Dos direcciones públicas

ngrok gratis tiene un solo dominio, así que ahí Negocios queda en `/business`. Para tener `business.pawibook.com`:

- **Azure** (producción): agrega `pawibook.com` y `business.pawibook.com` como dominios del mismo servicio y define `PAWIBOOK_URL_PUBLICA` y `PAWIBOOK_URL_NEGOCIOS`.
- **Cloudflare Tunnel** (gratis, desde la PC): con el DNS de `pawibook.com` en Cloudflare, publica los dos nombres hacia `http://localhost:8001`.
- **ngrok de pago** con dominios propios: `NGROK_DOMAIN` y `NGROK_DOMAIN_NEGOCIOS`.

## Producción en Azure

Una imagen Docker (`Dockerfile` → `produccion.py`) en Azure Container Apps, con PostgreSQL (`PAWIBOOK_DATABASE_URL`) y las fotos en Azure Files. El lanzamiento va por fases con `azure/lanzar.ps1`:

```powershell
.\azure\lanzar.ps1                    # plan: revisa y muestra qué hará (no cambia nada)
.\azure\lanzar.ps1 -Fase base         # base de datos y su usuario
.\azure\lanzar.ps1 -Fase app          # infraestructura, imagen y app (desde aquí Azure cobra)
.\azure\lanzar.ps1 -Fase dominios     # después de crear los registros DNS: dominios y HTTPS gratis
.\azure\lanzar.ps1 -Fase actualizar   # publicar una nueva versión del código
```

Antes hay que copiar `azure/config.ejemplo.ps1` como `azure/config.local.ps1` y completarlo (no se sube a GitHub).

## Correos con Resend

Pawibook envía la recuperación de contraseña, la bienvenida y el aviso de "tu contraseña cambió".

1. Crea una API key en [resend.com/api-keys](https://resend.com/api-keys) y ponla en `.env` como `RESEND_API_KEY`.
2. Verifica tu dominio en Resend (Domains) y define el remitente: `RESEND_FROM=Pawibook <notificaciones@pawibook.com>`.
   Sin dominio verificado se usa `onboarding@resend.dev`, que solo entrega al correo dueño de la cuenta de Resend.
3. Prueba el envío: `python correos.py tu@correo.com`.

Los enlaces de los correos apuntan al túnel de ngrok activo o a `PAWIBOOK_URL_PUBLICA`; nunca se arman con la cabecera `Host` de la petición.

## Seguridad

- Cabeceras de seguridad (CSP `frame-ancestors`/`form-action`, `nosniff`, `X-Frame-Options`, `Referrer-Policy`, HSTS por HTTPS).
- Todo envío que cambia datos y viene de otro sitio se rechaza (CSRF); la cookie de sesión es `HttpOnly`, `SameSite=Lax` y `Secure` por HTTPS.
- Límite de intentos: inicio de sesión, registro, recuperación de contraseña y mensajes a Pawi.
- Contraseñas con PBKDF2-SHA256 (600 000 iteraciones), política mínima y cierre de las demás sesiones al cambiarlas.
- Recuperación con enlace de un solo uso (60 min); solo se guarda su hash. La respuesta es la misma exista o no la cuenta.
- Fotos: solo JPEG/PNG/WEBP/GIF reales, máximo 10 MB y 40 MP; se re-guardan como WebP sin metadatos (EXIF/GPS).
- Coordenadas de mascotas redondeadas (~100 m). Registro de eventos en `logs/seguridad.log`.

Pruebas: `python -m unittest discover -s pruebas -v` (también corren en GitHub Actions en cada push).

## Archivos que nunca van al repositorio

`.env`, `.secret_key`, `credenciales_admin.txt`, `pawibook.db*`, `uploads/` y `logs/` (ver `.gitignore`).
