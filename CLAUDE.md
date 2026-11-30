# Pawibook — red social para mascotas

Web para perfiles de mascotas y entidades (veterinarias, tiendas, refugios, restaurantes, etc.), con amigos, búsqueda, pareja, adopciones, calendario con alertas, mapa, restaurantes pet friendly, perdidos y encontrados, catálogo de productos y servicios de los negocios, anuncios y el asistente **Pawi**.

**Marca: Pawibook** (dominio `pawibook.com`, verificado en Resend; correos desde `notificaciones@pawibook.com`). Todo se llama "pawibook": textos, `pawibook.db`, `pawibook.css/js`, cookie `pawibook_sesion`, variables `PAWIBOOK_*`, cuentas demo `@pawibook.demo`. Antes se llamaba "Pawbook": no reintroducir ese nombre. Pawibook no tiene relación con Zoria (otra empresa): no usar `zoriainc.com`. Logo nuevo (huella azul marino + "Pawi" azul / "book" verde) en `static/img/`: `logo.png`, `logo-claro.png` (fondos oscuros), `logo-full.png` (alta resolución), `icono.png`, `apple-touch-icon.png`, `correo-icono.png`, `compartir.png` (og:image 1200×630) y `static/favicon.ico`. Aún no está en producción: todo está listo para Azure (ver "Producción") y se lanza cuando el usuario lo indique.

## Stack
- FastAPI + Uvicorn, SQLAlchemy (SQLite `pawibook.db` en local; PostgreSQL en Azure con `PAWIBOOK_DATABASE_URL`), Jinja2 + CSS/JS propios (sin build).
- Leaflet (mapa, tiles de OpenStreetMap), marked + DOMPurify (Markdown del chat) desde cdnjs.
- Pawi: OpenAI **Responses API** con streaming NDJSON (mismo patrón que UFIto de la web UFI).
- Puerto **8001** (la web UFI usa 8000).

## Dos portales (como Uber y Uber Driver)
- **Pawibook** (familias): mascotas, feed, mapa, adopciones, perdidos, pet friendly, Pawi. **Pawibook Negocios** (`negocios.py`, plantillas en `templates/negocios/`): panel con estadísticas, perfil del negocio, publicaciones y respuestas, catálogo, adopciones (refugios), anuncios. Misma cuenta y misma base; el admin sigue en `/admin` de Pawibook.
- **Direcciones con "business", nunca "negocios"** (decisión del dueño): `business.pawibook.com`, `/business`, `/ir/business`. Los nombres internos siguen siendo `negocios` (`negocios.py`, `templates/negocios/`, `ir('negocios', ...)`, `PAWIBOOK_URL_NEGOCIOS`, `negocios@pawibook.demo`); si una ruta cambia de nombre, agrégala a `RUTAS_RENOMBRADAS` de `migrar_bd.py` para corregir las notificaciones guardadas.
- Rutas internas de Negocios bajo `/business/...`. `portales.PortalPorHost` decide el portal por host: en `business.*` (o el host de `PAWIBOOK_URL_NEGOCIOS`) traduce `/x` → `/business/x` y redirige `/business/x` → `/x` (308). Con un solo dominio (ngrok gratis) Negocios vive en `/business`. Local: http://localhost:8001 y http://business.localhost:8001.
- Enlaces en plantillas: `rp('/ruta')` = ruta del portal actual (con o sin `/business`); `ir('negocios', '/ruta')` / `ir('personas', '/ruta')` = salto al otro portal. En Python: `portales.rp/rn(request, ruta)` y `portales.enlace_ir`. Nunca escribas `/business/...` a mano en plantillas de Negocios.
- Las cookies son por host: el salto usa `/ir/business` y `/business/ir/personas`, que emiten un **pase** (itsdangerous, 60 s, un solo uso, misma IP y misma `version_sesion`) canjeado en `/entrar`. Mismo host: redirección directa.
- Familias solo trabaja con **mascotas** (`perfil_activo` ignora entidades; crear/editar entidades redirige a Negocios; `/anuncios` redirige). Negocios guarda el negocio activo en la sesión (`negocio_id`). Notificaciones: cada portal muestra las de sus perfiles (enlaces de Negocios guardados como `/business/...`).
- Login, registro, logout y demo son las mismas funciones para los dos portales (rutas dobles `/x` y `/business/x`); la demo de Negocios es `negocios@pawibook.demo`.

## Ejecutar
- `iniciar_local.bat` → `python main.py --abrir` → http://localhost:8001 (+ http://business.localhost:8001)
- `iniciar_ngrok.bat` → `python main.py --ngrok --abrir` → abre túnel con pyngrok, imprime y copia el enlace público. Ctrl+C cierra servidor y túnel.
- Configuración en `.env` (ver `.env.example`): `OPENAI_API_KEY`, `PAWIBOOK_MODELO`, `PAWIBOOK_PUERTO`, `NGROK_DOMAIN`, `PAWIBOOK_ADMIN_*`, `PAWIBOOK_DEMO`, `RESEND_API_KEY`, `RESEND_FROM`, `PAWIBOOK_URL_PUBLICA`, `PAWIBOOK_URL_NEGOCIOS`, `NGROK_DOMAIN_NEGOCIOS` (solo ngrok de pago), `PAWIBOOK_DB` / `PAWIBOOK_UPLOADS` / `PAWIBOOK_LOGS` (rutas alternativas, útiles para pruebas).
- Pruebas de seguridad: `python -m unittest discover -s pruebas -v` (base temporal, no tocan `pawibook.db` ni envían correos). Corren también en GitHub Actions (`.github/workflows/pruebas.yml`).
- Probar Resend: `python correos.py tu@correo.com` (con `--pruebas` usa `onboarding@resend.dev`, que solo entrega al dueño de la cuenta de Resend; `--vista archivo.html` guarda la vista previa sin enviar). La clave de Resend es de solo envío.
- Repo: https://github.com/andyterr170796/pawibook (**público**: nada de `.env`, `.secret_key`, `credenciales_admin.txt`, `pawibook.db*`, `uploads/`, `logs/`, `azure/*.local.*`).
- Pruebas contra PostgreSQL (como Azure): `PAWIBOOK_PRUEBAS_PG=postgresql+psycopg://...` (base vacía de pruebas; se borra). Las filas con id fijo necesitan `entorno.ajustar_secuencias()`.

## Producción (Azure) — opción "base compartida"
- **Arquitectura**: Container App `pawibook` (grupo `rg-pawibook-prod`, Central US, 0.25 vCPU / 0.5 GB, 1 réplica, siempre encendida) + base `pawibook` con usuario `pawibook_app` (máx. 10 conexiones) **dentro del servidor PostgreSQL de Zoria** + Azure Files para las fotos (montado en `/datos`) + imágenes en el registro ACR de Zoria. Dominios: `pawibook.com`, `business.pawibook.com` y `www` (redirige a `pawibook.com`). Costo estimado para Pawibook: ~US$9–11/mes.
- **Contenedor**: `Dockerfile` (python 3.12, `TZ=America/Lima`, usuario sin privilegios) → `produccion.py`, que no arranca si faltan `PAWIBOOK_DATABASE_URL` (PostgreSQL), `PAWIBOOK_SECRET_KEY`, `PAWIBOOK_ADMIN_EMAIL/PASSWORD`, `PAWIBOOK_URL_PUBLICA/NEGOCIOS`; fija `PAWIBOOK_PROXY=azure` (IP del visitante = **última** de `X-Forwarded-For`, ver `seguridad.ip_cliente`), `PAWIBOOK_LOGS=consola`, `PAWIBOOK_DEMO=0`. Sonda: `/salud`.
- **Lanzamiento**: `azure/lanzar.ps1` por fases: `plan` (solo lectura), `base` (US$0: crea base y usuario con `azure/preparar_base.py`, abre el firewall solo para esta PC y lo cierra), `app` (**empieza el cobro**), `dominios` (después de crear los registros DNS en Porkbun), `actualizar` (nueva imagen). Nombres de recursos de Zoria en `azure/config.local.ps1` y claves generadas en `azure/credenciales.local.json`: ninguno se sube (repo público).
- **PostgreSQL no corta textos**: todo valor guardado debe recortarse al largo de su columna `String(n)` (en SQLite no fallaba).
- **Mudanza futura** a un servidor propio (cuando crezca o pase a la cuenta del dueño): `pg_dump`/`pg_restore` de la base `pawibook` y cambiar el secreto `database-url` del Container App. Sin cambios de código.

## Archivos
| Archivo | Qué contiene |
|---|---|
| `main.py` | App FastAPI: rutas, sesión, cuenta/contraseña, recuperación, recordatorios, arranque y ngrok |
| `models.py` | Modelos: Usuario, TokenRecuperacion, Perfil (mascota/entidad), Seguimiento, Publicacion, MeGusta, Comentario, Evento, Lugar, Anuncio, Notificacion, InteresPareja, ReportePerdido, MascotaAdopcion, SolicitudAdopcion, Producto |
| `seguridad.py` | Cabeceras, rechazo de otros orígenes (CSRF), límite de cuerpo, cookie Secure en HTTPS, límite de intentos, política de contraseñas, `logs/seguridad.log` |
| `correos.py` | Envío con Resend (API HTTP, en hilo aparte); diseño de marca con la huella incrustada (`cid:`, `static/img/correo-icono.png`) y plantillas: prueba, recuperación, bienvenida, contraseña cambiada |
| `verificar_dependencias.py` | Lo usan los `.bat`: si falta una librería o está por debajo del mínimo de `requirements.txt` (solo `nombre>=versión`), sale con 1 y el `.bat` corre `pip install -r requirements.txt` |
| `migrar_bd.py` | Migración idempotente (`ALTER TABLE`; respaldo previo solo en SQLite); `main.py` y `produccion.py` la ejecutan al iniciar |
| `produccion.py`, `Dockerfile`, `.dockerignore` | Arranque e imagen para Azure Container Apps |
| `azure/` | `lanzar.ps1` (fases del lanzamiento), `preparar_base.py` (base y usuario en un PostgreSQL existente), `config.ejemplo.ps1` |
| `portales.py` | Portal por host, rutas `rp`/`rn`, enlaces entre portales y pase de un solo uso |
| `negocios.py` | Rutas de Pawibook Negocios (`/business/...`): panel, perfil del negocio, publicaciones, catálogo, adopciones y solicitudes, anuncios |
| `pruebas/` | `entorno.py` (base temporal común; importarlo antes que la app), `test_seguridad.py` (cada prueba reproduce un ataque), `test_portales.py` (separación de portales, hosts y pase), `test_adopciones.py` (adopciones y catálogo: permisos, avisos, correos, datos de contacto) |
| `catalogos.py` | Especies, razas, tags, categorías, amenidades pet friendly, tipos de aviso y radios de perdidos, tipos de evento, planes y precios de anuncios, países, distritos, íconos SVG |
| `utilidades.py` | Contraseñas (PBKDF2), imágenes (WebP, sin EXIF/GPS), fechas/edad/cumpleaños, distancia, avatar e íconos |
| `asistente.py` | Pawi: prompt, herramientas `buscar_en_pawibook` y `agendar_evento`, streaming |
| `seed.py` | Admin inicial y datos demo (solo si la BD está vacía); `complementar_demo()` agrega restaurantes y avisos demo a una BD demo existente |
| `templates/` | `base.html` (layout de familias, menú, chat), `_macros.html` (publicación, tarjetas, etc.), una plantilla por página; `adopciones.html` / `adopcion.html` (zona de adopciones y ficha con el formulario para postular); `negocios/` (layout, portada, panel, publicaciones, `catalogo.html`, `adopciones.html` + `adopcion_form.html`, anuncios, `_acceso.html`). `login.html`, `registro.html` y `perfil_form.html` sirven a los dos portales (`acceso_base`, `layout`, `accion_form`) |
| `static/` | `css/pawibook.css` (paleta en `:root`), `js/pawibook.js`, `img/` (logos, ícono), `img/deco/` (manchas y huellas del fondo, olas de la portada por defecto) |

## Conceptos clave
- **Una cuenta (`Usuario`) maneja varios `Perfil`** (mascotas y/o entidades). En Pawibook la mascota activa está en `Usuario.perfil_activo_id` (seguir, publicar, comentar y dar me gusta se hacen como ella); en Negocios el negocio activo está en la sesión (`negocio_id`).
- **Seguir** es perfil→perfil (`Seguimiento`). "Amigos" = mascotas seguidas; "Entidades" = entidades seguidas.
- **Pareja**: solo si ambas mascotas tienen `busca_pareja`, misma especie, sexo opuesto, ≥1 año y distinto dueño (`es_compatible`). "Me interesa" mutuo = match.
- **Calendario**: `Evento` por mascota + cumpleaños calculados (propios y de mascotas seguidas). `procesar_recordatorios()` crea notificaciones de alertas y cumpleaños (máx. cada 10 min por sesión, `Notificacion.clave` evita duplicados).
- **Mapa** (`/api/mapa`): entidades con coordenadas + `Lugar` (parques) + mascotas seguidas o del mismo distrito. Las coordenadas de mascotas se redondean (~100 m) por privacidad.
- **Anuncios** (en Pawibook Negocios, `/business/anuncios`): solo perfiles de entidad. Gratuitos para `refugio`/`centro_adopcion`/`caridad` o campañas gratuitas de vacunación/esterilización; pagados con plan (`PLANES_ANUNCIO`). Todos quedan `pendiente` hasta que un admin los aprueba en `/admin`. Pago: coordinación manual (no hay pasarela).
- **Adopciones** (`/adopciones`, `/adopciones/{id}`, públicas): `MascotaAdopcion` la publican desde Negocios (`/business/adopciones`) solo entidades de `ENTIDADES_ADOPCION` (`refugio`, `centro_adopcion`, `caridad`). Estados `disponible` → `reservado` ("En proceso", automático al aceptar una solicitud) → `adoptado` (cierra las solicitudes nuevas como `cerrada`). La edad se guarda como `nacimiento_aprox` (se calcula de años/meses con `nacimiento_desde_edad`) para que no quede vieja. Una familia (con sesión, sin necesidad de mascota) envía `SolicitudAdopcion` (teléfono + mensaje, una por mascota, 10/h por cuenta): el refugio recibe notificación (clave `solicitud:{id}`) y correo; al aceptar/no seleccionar se avisa a la familia por correo y, si tiene mascota, por notificación (`mascota_para_avisos`). Solo el refugio ve nombre, correo y teléfono del solicitante. La familia ve el estado en "Mis solicitudes" y puede retirarla. El mapa muestra cuántas hay en adopción por refugio.
- **Catálogo** (`/business/catalogo`): `Producto` (tipo producto/servicio, precio en texto libre, foto opcional, disponible) para cualquier negocio, máx. `MAX_PRODUCTOS`; se muestra en su perfil público `/p/{handle}`. Pawi busca adopciones y productos (`buscar_en_pawibook`, tipos `adopcion` y `producto`).
- **Restaurantes pet friendly** (`/pet-friendly`): entidades con `categoria="restaurante"` + `Lugar` tipo `restaurante`. Lo que ofrecen (terraza, agua, menú...) se guarda en `Perfil.tags` de la entidad con claves de `AMENIDADES_PET_FRIENDLY`. Capa `petfriendly` del mapa.
- **Perdidos y encontrados** (`/perdidos`): `ReportePerdido` (`tipo` perdido/encontrado, `estado` activo/resuelto, coords redondeadas). Al publicar, `avisar_reporte()` notifica a seguidores de la mascota, vecinos (mismo distrito o ≤ `RADIO_AVISO_KM`, una notificación por cuenta) y avisos que podrían coincidir (`coincidencias()`). Claves `aviso:{id}:{usuario_id}` / `coincide:{id}:{otro}`; al resolver se avisa a los mismos con `aviso-fin:`. La tabla usa AUTOINCREMENT para no reutilizar ids. Capa `perdidos` del mapa.
- **Perfiles públicos**: `/p/{handle}`, `/adopciones`, `/adopciones/{id}`, `/perdidos`, `/perdidos/{id}` y `/pet-friendly` se pueden ver sin sesión (para compartir por ngrok).
- **Seguridad** (mismo esquema que la Suite Zoria): todo POST/PUT/PATCH/DELETE con `Origin` ajeno (o `Sec-Fetch-Site: cross-site`) → 403; 120 escrituras/min por IP; login 5/min por IP y por correo con demora igual si el correo no existe; registro 5/h por IP; recuperación 3/h por correo y 5/h por IP; Pawi 10/min y 100/día por cuenta. Cuerpo máx. 25 MB. Imágenes solo JPEG/PNG/WEBP/GIF, ≤ 40 MP, re-guardadas como WebP. Contraseñas: 8–128, mayúscula, minúscula y número; PBKDF2 600 000 (se re-hashea al entrar). Uvicorn solo confía en `X-Forwarded-*` desde 127.0.0.1 (agente ngrok).
- **Sesión**: cookie firmada `pawibook_sesion` con `uid` y `ver`. `Usuario.version_sesion` sube al cambiar/restablecer la contraseña o al "cerrar las demás sesiones"; una cookie con otra `ver` deja de valer. Usa `iniciar_sesion(request, u)` para entrar. Logout solo por POST.
- **Correos (Resend)**: `/recuperar` → `TokenRecuperacion` (solo SHA-256, 60 min, un uso, uno nuevo anula los anteriores) → `/restablecer?token=`. Los enlaces usan `url_publica()` (`PAWIBOOK_URL_PUBLICA` → túnel ngrok → localhost), **nunca** la cabecera Host. No se envía a cuentas demo ni a dominios ficticios (`correos.es_destino_entregable`). Respuesta idéntica exista o no la cuenta.
- **Cuentas demo** (`demo@`, `vecinos@` y `negocios@pawibook.demo`): contraseña aleatoria, se entra con el botón demo; no pueden cambiar contraseña, cerrar sesiones ni recibir correos.

## Convenciones
- **Colores** (de `Color y Letra.pptx` y el logo): azul marino `--azul` #013A6F (botones principales, íconos), verde del logo `--verde` #87AD56 (acentos, CTA `btn-verde` con texto azul), `--verde-oscuro` #2F6830 (texto sobre verdes claros, éxito), crema `--fondo` #F8F5EC, arena `--arena*` (avisos y pendientes: `chip-arena`, `alerta-arena`). El verde del logo no sirve como color de texto sobre fondos claros (poco contraste). `correos.py` repite la paleta en sus constantes. Ya no existe el ámbar.
- Plantillas: `{% extends "base.html" %}` + `{% import "_macros.html" as m with context %}`; bloques `titulo`, `contenido`, `derecha`, `head`, `scripts`, `scripts_previos`. `shell_clase` = `sin-derecha` para páginas sin columna derecha.
- Íconos: `{{ icono('nombre', tam) }}` (definidos en `catalogos.ICONOS`). Avatares: `{{ avatar(perfil, tam) }}`.
- Mensajes flash: `flash(request, texto, "ok"|"error")`.
- Sin migraciones automáticas: si agregas columnas, agrégalas a `COLUMNAS_NUEVAS` de `migrar_bd.py` (respalda `pawibook.db` y hace el `ALTER TABLE`; las tablas nuevas las crea `create_all`).
- Formularios que cambian datos: siempre `method="post"` (el chequeo de origen y SameSite=Lax protegen POST, no GET). Redirecciones con `siguiente_seguro()` / `volver()`, nunca a una URL recibida sin validar.
- Rutas con formulario que deben limitar intentos: `intentos_agotados(request, (ámbito, clave, límite, ventana_seg))` y re-renderizar con `con_estado(..., 429)`; en `/api/` usar `seguridad.limitar(...)`.
- Contraseñas nuevas: validar con `seguridad.error_password()`; tras cambiarla subir `version_sesion` y avisar con `avisar_cambio_password(u)`.
