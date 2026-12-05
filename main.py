"""Pawibook — red social para mascotas (FastAPI + SQLite + Jinja2).

Dos portales en el mismo servidor (ver portales.py): Pawibook para las familias y Pawibook Negocios
(negocios.py) para veterinarias, tiendas, refugios y restaurantes.

Ejecutar:  python main.py            (local: http://localhost:8001 y http://business.localhost:8001)
           python main.py --ngrok    (además publica un enlace https con ngrok)
"""
import hashlib
import math
import mimetypes
import os
import random
import re
import secrets
import sys
from datetime import date, datetime, timedelta
from typing import List, Optional
from urllib.parse import quote, urlencode, urlsplit

from utilidades import cargar_env

cargar_env()

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeTimedSerializer
from jinja2 import pass_context
from markupsafe import Markup
from sqlalchemy import func, text
from sqlalchemy.dialects import postgresql as dialecto_pg, sqlite as dialecto_sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from starlette.middleware.sessions import SessionMiddleware

import asistente
import catalogos as cat
import citas
import correos
import familia
import metricas
import negocios
import portales
import etiquetas
import push
import resenas
import seguridad
import social
import trivia
from models import (
    Anuncio, Comentario, CuentaSocial, DuenoMascota, EnvioFormulario, Evento, Historia, InteresPareja, Lugar, MascotaAdopcion, MeGusta,
    MeGustaComentario, Notificacion, Perfil, Producto, Publicacion, ReportePerdido, SessionLocal, Seguimiento,
    SolicitudAdopcion, TokenRecuperacion, Usuario, VistaHistoria, VistaPublicacion, engine,
)
from seed import DEMO_EMAIL
from utilidades import (
    BASE_DIR, UPLOADS_DIR, a_fecha, a_float, a_int, avatar, borrar_archivo, contar_palabras,
    coordenada_aproximada, cumple_en_fecha, dias_texto, distancia_km, edad_anios, edad_texto,
    emoji_perfil, enlazar_texto, fecha_corta, fecha_larga, gastar_verificacion, guardar_imagen, hace,
    hash_password, icono, limpiar_apellido, limpiar_tags, MESES, meses_texto, necesita_rehash, normalizar,
    obtener_secret_key, precio_texto, proximo_cumpleanos, ruc_valido, slugify, url_segura, verificar_password,
)

PUERTO = int(os.getenv("PAWIBOOK_PUERTO", "8001"))
os.makedirs(UPLOADS_DIR, exist_ok=True)

SESION_COOKIE = "pawibook_sesion"
LIMITE_LOGIN_POR_MINUTO = int(os.getenv("PAWIBOOK_LIMITE_LOGIN", "5"))
LIMITE_PAWI_POR_MINUTO = int(os.getenv("PAWIBOOK_LIMITE_PAWI_MINUTO", "10"))
LIMITE_PAWI_POR_DIA = int(os.getenv("PAWIBOOK_LIMITE_PAWI_DIA", "100"))
MINUTOS_RECUPERACION = 60
HORAS_VERIFICACION = 48  # vigencia del enlace para confirmar el correo al registrarse

CLAVE_SECRETA = obtener_secret_key()
portales.configurar(CLAVE_SECRETA)
FIRMA_CORREO = URLSafeTimedSerializer(CLAVE_SECRETA, salt="pawibook-confirmar-correo")

app = FastAPI(title="Pawibook", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware, secret_key=CLAVE_SECRETA, session_cookie=SESION_COOKIE,
    max_age=60 * 60 * 24 * 30, same_site="lax",
)
app.add_middleware(seguridad.CookieSegura, nombre_cookie=SESION_COOKIE)

# Orígenes aceptados además del propio host (se completa al abrir ngrok). Ver seguridad.es_origen_ajeno.
ORIGENES_PERMITIDOS = {f"http://localhost:{PUERTO}", f"http://127.0.0.1:{PUERTO}",
                       f"http://business.localhost:{PUERTO}"}
ORIGENES_PERMITIDOS.update(o.strip().rstrip("/").lower() for o in
                           (os.getenv("PAWIBOOK_ORIGENES", "") + "," + os.getenv("PAWIBOOK_URL_PUBLICA", "")
                            + "," + os.getenv("PAWIBOOK_URL_NEGOCIOS", "")).split(",") if o.strip())
seguridad.instalar_protecciones(app, ORIGENES_PERMITIDOS)
app.add_middleware(seguridad.LimiteCuerpo)
# Cuenta las páginas vistas (metricas.py). Va dentro de PortalPorHost para ver las rutas ya traducidas.
app.add_middleware(metricas.ContadorVisitas)
# El más externo: decide el portal y traduce business.host/... -> /business/... antes que todo lo demás.
app.add_middleware(portales.PortalPorHost)

# Python 3.12 (la imagen de Azure) no conoce .webp y lo serviría como application/octet-stream; con nosniff
# algunos navegadores no lo mostrarían. Todas las fotos subidas son WebP.
mimetypes.add_type("image/webp", ".webp")
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
app.mount("/uploads", StaticFiles(directory=UPLOADS_DIR), name="uploads")

templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
templates.env.globals.update(
    icono=icono, avatar=avatar, cat=cat, edad_texto=edad_texto, emoji_perfil=emoji_perfil,
    proximo_cumpleanos=proximo_cumpleanos, dias_texto=dias_texto, fecha_larga=fecha_larga,
    fecha_corta=fecha_corta, MESES=MESES, meses_texto=meses_texto, precio_texto=precio_texto,
    trivia_temas=trivia.TEMAS, correo_pawibook=correos.CORREO_PAWIBOOK,
)
# definida más abajo; las plantillas la llaman al renderizar
templates.env.globals["clave_envio"] = lambda: clave_envio()
templates.env.filters.update(hace=hace, enlazar=enlazar_texto, fecha_corta=fecha_corta, fecha_larga=fecha_larga)


@pass_context
def _rp(ctx, ruta="/"):
    """Ruta dentro del portal actual (en Negocios con host propio: sin /business)."""
    return portales.rp(ctx["request"], ruta)


@pass_context
def _ir(ctx, portal, ruta="/"):
    """Enlace al otro portal que conserva la sesión: ir('negocios', '/anuncios'), ir('personas', '/p/rocky')."""
    return portales.enlace_ir(ctx["request"], portal, ruta)


@pass_context
def _enlazar(ctx, texto, menciones=None):
    """texto|enlazar(post.menciones): URLs, #hashtags y @menciones. En Negocios llevan al portal de las familias."""
    req = ctx.get("request")
    if req is not None and portales.en_negocios(req):
        return enlazar_texto(texto, menciones, lambda ruta: portales.enlace_ir(req, "personas", ruta))
    return enlazar_texto(texto, menciones)


templates.env.filters["enlazar"] = _enlazar


templates.env.globals.update(rp=_rp, ir=_ir)


# =================================================================== infraestructura

class RedirigirA(Exception):
    def __init__(self, url: str):
        self.url = url


@app.exception_handler(RedirigirA)
async def _redirigir(request: Request, exc: RedirigirA):
    return RedirectResponse(exc.url, status_code=303)


@app.exception_handler(404)
async def _no_encontrado(request: Request, exc):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "No encontrado"}, status_code=404)
    publica = getattr(request.state, "ruta_publica", "")
    if (portales.con_host_propio(request) and "endpoint" not in request.scope and request.method in ("GET", "HEAD")
            and portales.base_personas(request)):
        # business.pawibook.com/p/rocky no existe en Negocios: es una página de Pawibook, se lleva allá.
        consulta = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(portales.base_personas(request) + publica + consulta, status_code=307)
    with SessionLocal() as db:
        u = usuario_sesion(request, db)
        p = perfil_activo(u, db) if u else None
        resp = render(request, db, "error.html", u, p, titulo="No encontramos esta página",
                      mensaje="Puede que el enlace esté mal escrito o que el perfil ya no exista.")
        resp.status_code = 404
        return resp


@app.exception_handler(429)
async def _limite(request: Request, exc):
    """Demasiados intentos: página amable en vez de JSON (en /api/ sí JSON)."""
    detalle = getattr(exc, "detail", None) or seguridad.MENSAJE_LIMITE
    cabeceras = getattr(exc, "headers", None) or {}
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": detalle}, status_code=exc.status_code, headers=cabeceras)
    with SessionLocal() as db:
        u = usuario_sesion(request, db)
        p = perfil_activo(u, db) if u else None
        resp = render(request, db, "error.html", u, p, titulo="Espera un momento", mensaje=detalle)
        resp.status_code = exc.status_code
        resp.headers.update(cabeceras)
        return resp


def obtener_db(request: Request) -> Session:
    return request.state.db


# Los navegadores, buscadores y celulares piden estos íconos en la raíz aunque la página diga dónde están.
ICONOS_RAIZ = {
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/apple-touch-icon.png": ("img/apple-touch-icon.png", "image/png"),
    "/apple-touch-icon-precomposed.png": ("img/apple-touch-icon.png", "image/png"),
}


def _icono_raiz(archivo: str, tipo: str):
    def servir():
        return FileResponse(os.path.join(BASE_DIR, "static", archivo), media_type=tipo,
                            headers={"Cache-Control": "public, max-age=604800"})
    return servir


for _ruta, (_archivo, _tipo) in ICONOS_RAIZ.items():
    app.get(_ruta, include_in_schema=False)(_icono_raiz(_archivo, _tipo))


@app.get("/salud", include_in_schema=False)
def salud(request: Request):
    """Para las sondas de Azure: 200 si la app y la base responden, 503 si no."""
    try:
        obtener_db(request).execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"ok": False}, status_code=503)
    return {"ok": True}


@app.middleware("http")
async def _sesion_db(request: Request, call_next):
    if request.url.path.startswith(("/static/", "/uploads/")):
        return await call_next(request)
    db = SessionLocal()
    request.state.db = db
    try:
        respuesta = await call_next(request)
    finally:
        db.close()
    return respuesta


def flash(request: Request, texto: str, tipo: str = "ok"):
    request.session["flash"] = {"texto": texto, "tipo": tipo}


def volver(request: Request, por_defecto: str = "/") -> str:
    """Página desde la que vino el formulario, solo si es de este mismo sitio (nunca otro dominio)."""
    ref = urlsplit(request.headers.get("referer") or "")
    host = (request.headers.get("host") or "").lower()
    if ref.scheme in ("http", "https") and host and ref.netloc.lower() == host:
        return siguiente_seguro((ref.path or "/") + (f"?{ref.query}" if ref.query else ""))
    return por_defecto


def siguiente_seguro(url: Optional[str]) -> str:
    """Solo rutas internas: "/algo". Bloquea "//otro.com", "/\\otro.com" y caracteres de control,
    que el navegador convertiría en un salto a otro dominio."""
    if (url and url.startswith("/") and not url.startswith("//") and "\\" not in url
            and not any(ord(c) < 32 or ord(c) == 127 for c in url)):
        return url
    return "/"


def url_publica() -> str:
    """Dirección base para los enlaces que salen por correo.

    Nunca se arma con la cabecera Host de la petición: alguien podría pedir la recuperación de una cuenta
    ajena con "Host: sitio-malicioso" y el enlace con el token llegaría apuntando a su sitio.
    """
    for candidata in (os.getenv("PAWIBOOK_URL_PUBLICA"), URL_TUNEL):
        if candidata and candidata.strip():
            return candidata.strip().rstrip("/")
    return f"http://localhost:{PUERTO}"


URL_TUNEL = None  # enlace https de ngrok, se fija al abrir el túnel


def url_publica_negocios() -> str:
    """Base de Pawibook Negocios para los correos: su dirección propia o /business de la dirección pública."""
    return portales.url_negocios_configurada() or f"{url_publica()}{portales.PREFIJO}"


def es_cuenta_demo(u: Usuario) -> bool:
    """Cuentas compartidas o ficticias: no cambian contraseña ni reciben correos."""
    return u.email == DEMO_EMAIL or u.email.endswith("@pawibook.demo")  # demo, vecinos y negocios


def iniciar_sesion(request: Request, u: Usuario):
    request.session.clear()
    request.session["uid"] = u.id
    request.session["ver"] = u.version_sesion or 0
    request.session["entrada"] = secrets.token_hex(4)  # la ventana de las notificaciones vuelve a preguntar al entrar


def usuario_sesion(request: Request, db: Session) -> Optional[Usuario]:
    uid = request.session.get("uid")
    if not uid:
        return None
    u = db.get(Usuario, uid)
    # Al cambiar la contraseña sube version_sesion: las cookies emitidas antes dejan de valer.
    # Sin el correo confirmado no hay sesión (ver «confirmar el correo»).
    if not u or request.session.get("ver", 0) != (u.version_sesion or 0) or not u.correo_verificado:
        request.session.clear()
        return None
    return u


def requiere_usuario(request: Request, db: Session) -> Usuario:
    u = usuario_sesion(request, db)
    if not u:
        destino = request.url.path
        if request.url.query:
            destino += "?" + request.url.query
        raise RedirigirA(portales.rp(request, "/login") + "?next=" + quote(destino))
    return u


def perfil_activo(u: Optional[Usuario], db: Session) -> Optional[Perfil]:
    """Mascota con la que se usa el portal de familias. Los negocios se manejan en Pawibook Negocios."""
    if not u:
        return None
    mascotas = [x for x in u.mis_perfiles if x.presente]  # las que están en memoria no se usan
    actual = next((x for x in mascotas if x.id == u.perfil_activo_id), None)
    if actual:
        return actual
    if mascotas:
        u.perfil_activo_id = mascotas[0].id
        db.commit()
        return mascotas[0]
    return None


def requiere_perfil(request: Request, db: Session):
    u = requiere_usuario(request, db)
    p = perfil_activo(u, db)
    if not p:
        raise RedirigirA("/perfil/nuevo")
    procesar_recordatorios(request, db, u)
    return u, p


def requiere_api(request: Request, db: Session):
    u = usuario_sesion(request, db)
    if not u:
        raise HTTPException(401, "Inicia sesión para continuar.")
    p = perfil_activo(u, db)
    if not p:
        raise HTTPException(400, "Primero crea un perfil.")
    return u, p


# Microsoft Clarity (analítica de uso): solo con PAWIBOOK_CLARITY_ID, solo si la persona acepta (_clarity.html) y
# nunca en páginas con datos privados o con enlaces de correo en la dirección (tokens). En Pawibook Negocios, solo
# las páginas sin sesión (portada, entrar, registro): el panel muestra nombres y contactos de las familias.
CLARITY_ID_VALIDO = re.compile(r"^[a-z0-9]{6,20}$")
SIN_CLARITY = ("/cuenta", "/superadmin", "/admin", "/verificar", "/restablecer", "/recuperar", "/entrar", "/citas",
               "/personal", "/notificaciones", "/business/verificar", "/business/entrar")


def clarity_de(request: Request, u) -> str:
    ident = os.getenv("PAWIBOOK_CLARITY_ID", "").strip().lower()
    ruta = request.url.path
    if (not CLARITY_ID_VALIDO.match(ident) or ruta.startswith(SIN_CLARITY) or ruta.endswith("/cita")
            or (portales.en_negocios(request) and u)):
        return ""
    return ident


def render(request: Request, db: Session, plantilla: str, u=None, p=None, **ctx):
    en_negocios = portales.en_negocios(request)
    mascotas = [x for x in u.mis_perfiles if x.presente] if u else []
    entidades = [x for x in u.mis_perfiles if x.es_entidad] if u else []
    sin_leer = 0
    pendientes_admin = 0
    if u:
        # Cada portal avisa de lo suyo: familias -> sus mascotas; Negocios -> sus negocios.
        ids = [x.id for x in (entidades if en_negocios else mascotas)]
        if ids:
            sin_leer = db.query(func.count(Notificacion.id)).filter(
                Notificacion.perfil_id.in_(ids), Notificacion.leida.is_(False)).scalar()
        if u.es_admin:  # anuncios por aprobar + negocios que esperan la revisión de su RUC
            pendientes_admin = (db.query(func.count(Anuncio.id)).filter(Anuncio.estado == "pendiente").scalar()
                                + db.query(func.count(Perfil.id)).filter(Perfil.verificacion == "pendiente").scalar())
    datos = {
        "usuario": u, "perfil": p, "mis_perfiles": mascotas, "mis_negocios": entidades,
        "mis_recuerdos": [x for x in u.mis_perfiles if x.es_mascota and x.en_memoria] if u else [],
        "portal": "negocios" if en_negocios else "personas",
        "notif_sin_leer": sin_leer, "pendientes_admin": pendientes_admin, "es_superadmin": metricas.es_superadmin(u),
        # mascotas que la cuenta creó o comparte (para «Tu mascota», borrar publicaciones, no seguirse a sí misma)
        "ids_mios": {x.id for x in u.mis_perfiles} if u else set(),
        "familia_sin_leer": familia.sin_leer(db, u) if u and not en_negocios else {},
        "push_publica": push.clave_publica() if u and push.disponible() else "",
        "flash": request.session.pop("flash", None), "hoy": date.today(),
        "asistente_activo": asistente.disponible(), "ruta": request.url.path, "clarity_id": clarity_de(request, u),
    }
    datos.update(ctx)
    return templates.TemplateResponse(request, plantilla, datos)


# ------------------------------------------------------------ idempotencia de los formularios que crean algo
def clave_envio() -> Markup:
    """Campo oculto con una clave nueva de un solo uso: va dentro de cada formulario que crea algo."""
    return Markup(f'<input type="hidden" name="clave_envio" value="{secrets.token_urlsafe(18)}">')


def apartar_envio(db: Session, u: Usuario, form) -> Optional[str]:
    """None = es la primera vez: la clave queda apartada en esta transacción (se confirma con lo que se crea; si hay
    un error, db.rollback() la libera). Texto = ese formulario ya se procesó: a dónde volver, sin crear nada.
    Sin clave (formularios viejos en caché) no hay control."""
    clave = (form.get("clave_envio") or "").strip()[:40]
    if not clave:
        return None
    db.add(EnvioFormulario(clave=clave, usuario_id=u.id))
    try:
        db.flush()  # con otra petición igual en curso, la base espera a que termine y luego rechaza la clave
    except IntegrityError:
        db.rollback()
        previo = db.query(EnvioFormulario).filter(EnvioFormulario.clave == clave).first()
        seguridad.registrar("formulario_repetido", usuario=u.id)
        return (previo.destino if previo and previo.usuario_id == u.id and previo.destino else None) or "/"
    return None


def marcar_envio(db: Session, form, destino: str):
    """Guarda a dónde llevó el formulario (antes del commit), para mandar ahí a un envío repetido."""
    clave = (form.get("clave_envio") or "").strip()[:40]
    if clave:
        db.query(EnvioFormulario).filter(EnvioFormulario.clave == clave).update(
            {"destino": destino[:300]}, synchronize_session=False)


def notificar(db: Session, perfil_id: int, tipo: str, texto: str, enlace: str = None,
              actor_id: int = None, clave: str = None):
    if actor_id and actor_id == perfil_id:
        return
    if clave and db.query(Notificacion.id).filter(Notificacion.clave == clave).first():
        return
    db.add(Notificacion(perfil_id=perfil_id, tipo=tipo, texto=texto[:400], enlace=enlace,
                        actor_id=actor_id, clave=clave))
    push.avisar_notificacion(db, perfil_id, texto, enlace, actor_id)  # aviso del navegador, si lo activó


def ids_seguidos(db: Session, usuario_id: int) -> set:
    """Perfiles (mascotas y negocios) que sigue la cuenta. Seguir es de la cuenta del dueño, no de cada mascota."""
    return {i for (i,) in db.query(Seguimiento.perfil_id).filter(Seguimiento.usuario_id == usuario_id)}


def nombre_familia(u: Usuario) -> str:
    """Cómo ven los demás a una cuenta: por sus mascotas (el nombre del dueño no se muestra)."""
    nombres = [x.nombre for x in u.perfiles if x.presente]  # las que creó (las compartidas son de otra familia)
    if not nombres:
        return "Una familia de Pawibook"
    if len(nombres) > 3:
        nombres = nombres[:3] + [f"{len(nombres) - 3} más"]
    return "La familia de " + (nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1])


def procesar_recordatorios(request: Request, db: Session, u: Usuario):
    """Crea notificaciones de alertas del calendario y cumpleaños (como máximo cada 10 minutos)."""
    ahora = datetime.now().timestamp()
    if ahora - request.session.get("ult_recordatorio", 0) < 600:
        return
    request.session["ult_recordatorio"] = ahora
    crear_recordatorios(db, u)


def crear_recordatorios(db: Session, u: Usuario):
    """Alertas del calendario y cumpleaños pendientes de una cuenta. La llaman procesar_recordatorios (al navegar) y
    push.revisar_recordatorios (en segundo plano, para que el aviso llegue aunque no abra Pawibook)."""
    hoy = date.today()
    mascotas = [p for p in u.mis_perfiles if p.presente]  # sin recordatorios para las que están en memoria
    if not mascotas:
        return
    ids = [m.id for m in mascotas]
    nombres = {m.id: m.nombre for m in mascotas}

    eventos = db.query(Evento).filter(
        Evento.perfil_id.in_(ids), Evento.alerta_dias.isnot(None), Evento.alerta_enviada.is_(False),
        Evento.fecha >= hoy).all()
    for e in eventos:
        if e.fecha - timedelta(days=e.alerta_dias) <= hoy:
            emoji = cat.TIPOS_EVENTO.get(e.tipo, ("", "📌"))[1]
            cuando = dias_texto((e.fecha - hoy).days)
            notificar(db, e.perfil_id, "recordatorio",
                      f"{emoji} Recordatorio: {e.titulo} de {nombres[e.perfil_id]} es {cuando}"
                      + (f" a las {e.hora}" if e.hora else "") + ".",
                      f"/calendario?mes={e.fecha:%Y-%m}", clave=f"alerta:{e.id}:{e.fecha:%Y%m%d}:{e.alerta_dias}")
            e.alerta_enviada = True

    for m in mascotas:
        cumple, dias = proximo_cumpleanos(m.fecha_nacimiento, hoy)
        if cumple and dias == 0:
            anios = cumple.year - m.fecha_nacimiento.year
            notificar(db, m.id, "cumpleanos", f"🎂 ¡Hoy {m.nombre} cumple {anios} {'año' if anios == 1 else 'años'}! "
                      "Comparte una foto para celebrarlo.", "/", clave=f"cumple-propio:{m.id}:{hoy.year}")
        elif cumple and dias == 7:
            notificar(db, m.id, "cumpleanos", f"🎁 En una semana es el cumpleaños de {m.nombre}.",
                      f"/calendario?mes={cumple:%Y-%m}", clave=f"cumple-semana:{m.id}:{hoy.year}")

    destino = mascota_para_avisos(u)
    amigos = (db.query(Perfil).join(Seguimiento, Seguimiento.perfil_id == Perfil.id)
              .filter(Seguimiento.usuario_id == u.id, Perfil.tipo == "mascota", Perfil.en_memoria.is_(False),
                      Perfil.fecha_nacimiento.isnot(None)).all())
    for amigo in amigos:
        if destino and cumple_en_fecha(amigo.fecha_nacimiento, hoy):
            notificar(db, destino, "cumpleanos", f"🎂 Hoy es el cumpleaños de {amigo.nombre}. ¡Salúdalo!",
                      f"/p/{amigo.handle}", actor_id=amigo.id, clave=f"cumple:u{u.id}:{amigo.id}:{hoy.year}")
    db.commit()


def handle_unico(db: Session, nombre: str, excluir_id: int = None) -> str:
    base = slugify(nombre)
    candidato, n = base, 1
    while True:
        q = db.query(Perfil.id).filter(Perfil.handle == candidato)
        if excluir_id:
            q = q.filter(Perfil.id != excluir_id)
        if not q.first():
            return candidato
        n += 1
        candidato = f"{base}-{n}"


def preparar_publicaciones(db: Session, posts: list, p: Optional[Perfil]):
    """Agrega n_likes y me_gusta a cada publicación."""
    ids = [x.id for x in posts]
    conteo, mios = {}, set()
    if ids:
        conteo = dict(db.query(MeGusta.publicacion_id, func.count(MeGusta.id))
                      .filter(MeGusta.publicacion_id.in_(ids)).group_by(MeGusta.publicacion_id).all())
        if p:
            mios = {i for (i,) in db.query(MeGusta.publicacion_id)
                    .filter(MeGusta.perfil_id == p.id, MeGusta.publicacion_id.in_(ids))}
    for x in posts:
        x.n_likes = conteo.get(x.id, 0)
        x.me_gusta = x.id in mios
    comentarios = [c for x in posts for c in x.comentarios]
    preparar_comentarios(db, comentarios, p)
    validas = etiquetas.menciones_validas(db, [x.texto for x in posts] + [c.texto for c in comentarios])
    for x in [*posts, *comentarios]:  # @menciones que se enlazan (perfiles que existen y no están en memoria)
        x.menciones = validas
    return posts


def preparar_comentarios(db: Session, comentarios: list, p: Optional[Perfil]):
    """Agrega n_corazones y corazon (si `p` ya le dio corazón) a cada comentario."""
    ids = [c.id for c in comentarios]
    conteo, mios = {}, set()
    if ids:
        conteo = dict(db.query(MeGustaComentario.comentario_id, func.count(MeGustaComentario.id))
                      .filter(MeGustaComentario.comentario_id.in_(ids))
                      .group_by(MeGustaComentario.comentario_id).all())
        if p:
            mios = {i for (i,) in db.query(MeGustaComentario.comentario_id)
                    .filter(MeGustaComentario.perfil_id == p.id, MeGustaComentario.comentario_id.in_(ids))}
    for c in comentarios:
        c.n_corazones = conteo.get(c.id, 0)
        c.corazon = c.id in mios


def consulta_publicaciones(db: Session):
    return db.query(Publicacion).options(
        selectinload(Publicacion.autor).selectinload(Perfil.usuario),  # «Familia …» en las mascotas
        selectinload(Publicacion.comentarios).selectinload(Comentario.autor),
    )


def anuncios_activos(db: Session, tipo: str, limite: int, contar: bool = True):
    hoy = date.today()
    lista = (db.query(Anuncio).options(selectinload(Anuncio.anunciante))
             .filter(Anuncio.tipo == tipo, Anuncio.estado == "activo",
                     (Anuncio.fecha_inicio.is_(None)) | (Anuncio.fecha_inicio <= hoy),
                     (Anuncio.fecha_fin.is_(None)) | (Anuncio.fecha_fin >= hoy)).all())
    random.shuffle(lista)
    lista = lista[:limite]
    if contar:
        for a in lista:
            a.impresiones = (a.impresiones or 0) + 1
        db.commit()
    return lista


def mis_mascotas(u: Usuario):
    """Mascotas de la cuenta que no están en memoria (calendario, avisos de perdidos, selector)."""
    return [x for x in u.mis_perfiles if x.presente]


def ids_en_memoria(db: Session) -> set:
    """Mascotas en memoria: solo su dueño las ve (en Personal); no salen en inicios, búsquedas ni mapas."""
    return {i for (i,) in db.query(Perfil.id).filter(Perfil.en_memoria.is_(True))}


def ids_oficiales(db: Session) -> set:
    """Cuenta oficial «Pawibook»: sus consejos salen en el inicio de todas las familias, la sigan o no."""
    return {i for (i,) in db.query(Perfil.id).filter(Perfil.oficial.is_(True))}


# =================================================================== acceso

POR_PAGINA_INICIO = 20
CANDIDATOS_INICIO = 400  # las publicaciones más recientes que se ordenan en cada carga


def ordenar_inicio(db: Session, u: Usuario, p: Perfil, seguidos: set, desde: datetime) -> list:
    """El inicio, como en Facebook: [(id, sugerida)] de la publicación más interesante a la menos.

    Entran todas las publicaciones recientes (no solo las de quienes sigue la cuenta, para que el inicio no se vea
    vacío): primero pesan las de perfiles seguidos, las propias recién publicadas y la cuenta oficial; las de otros
    («Sugerido para ti») suman si son del mismo distrito o de la misma especie que la mascota activa. Todas pierden
    peso con las horas y ganan con me gusta y comentarios. Las que la cuenta ya vio en su inicio antes de `desde`
    (o a las que ya les dio me gusta) bajan mucho: así primero salen las nuevas. `desde` es la hora de la primera
    página: las siguientes páginas usan el mismo orden y no repiten."""
    memoria = ids_en_memoria(db)
    mios = {x.id for x in u.mis_perfiles}
    oficiales = ids_oficiales(db)
    q = (db.query(Publicacion.id, Publicacion.perfil_id, Publicacion.creado, Perfil.tipo, Perfil.distrito,
                  Perfil.especie)
         .join(Perfil, Perfil.id == Publicacion.perfil_id))
    if memoria:
        q = q.filter(~Publicacion.perfil_id.in_(memoria))
    filas = q.order_by(Publicacion.id.desc()).limit(CANDIDATOS_INICIO).all()
    ids = [f.id for f in filas]
    if not ids:
        return []
    likes = dict(db.query(MeGusta.publicacion_id, func.count(MeGusta.id))
                 .filter(MeGusta.publicacion_id.in_(ids)).group_by(MeGusta.publicacion_id).all())
    comentarios = dict(db.query(Comentario.publicacion_id, func.count(Comentario.id))
                       .filter(Comentario.publicacion_id.in_(ids)).group_by(Comentario.publicacion_id).all())
    vistas = {i for (i,) in db.query(VistaPublicacion.publicacion_id).filter(
        VistaPublicacion.usuario_id == u.id, VistaPublicacion.publicacion_id.in_(ids),
        VistaPublicacion.primera_vez < desde)}
    if mios:
        vistas |= {i for (i,) in db.query(MeGusta.publicacion_id).filter(
            MeGusta.perfil_id.in_(mios), MeGusta.publicacion_id.in_(ids))}
    ahora, distrito = datetime.now(), normalizar(p.distrito or "")
    puntajes = []
    for f in filas:
        horas = max(0.0, (ahora - f.creado).total_seconds() / 3600) if f.creado else 999
        frescura = 1 / (1 + horas / 18) ** 1.3
        sugerida = False
        if f.perfil_id in mios:
            afinidad = 4.0 if horas < 2 else 1.3  # lo que acabas de publicar sale arriba
        elif f.perfil_id in seguidos:
            afinidad = 2.2
        elif f.perfil_id in oficiales:
            afinidad = 1.6
        else:
            sugerida = True
            afinidad = 1.0 + (0.4 if distrito and normalizar(f.distrito or "") == distrito else 0) \
                + (0.2 if f.tipo == "mascota" and f.especie == p.especie else 0)
        interaccion = 1 + 0.12 * math.log1p(likes.get(f.id, 0) + 2 * comentarios.get(f.id, 0))
        puntaje = afinidad * frescura * interaccion * (0.3 if f.id in vistas else 1.0)
        puntajes.append((puntaje, f.id, sugerida))
    puntajes.sort(key=lambda x: (-x[0], -x[1]))
    return [(i, s) for _, i, s in puntajes]


def marcar_vistas(db: Session, u: Usuario, ids: list):
    """Las publicaciones que acaban de salir en el inicio quedan como vistas (la primera vez cuenta)."""
    if not ids:
        return
    insertar = dialecto_pg.insert if engine.dialect.name == "postgresql" else dialecto_sqlite.insert
    ahora = datetime.now()
    db.execute(insertar(VistaPublicacion.__table__).values(
        [{"usuario_id": u.id, "publicacion_id": i, "primera_vez": ahora} for i in ids]).on_conflict_do_nothing())
    db.commit()


@app.get("/", response_class=HTMLResponse)
def inicio(request: Request, pagina: int = 1, t: Optional[int] = None):
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    if not u:
        hay_demo = db.query(Usuario.id).filter(Usuario.email == DEMO_EMAIL).first() is not None
        n_mascotas = db.query(func.count(Perfil.id)).filter(Perfil.tipo == "mascota").scalar()
        n_entidades = db.query(func.count(Perfil.id)).filter(Perfil.tipo == "entidad").scalar()
        return render(request, db, "landing.html", hay_demo=hay_demo, n_mascotas=n_mascotas, n_entidades=n_entidades,
                      proveedores_sociales=social.disponibles())
    u, p = requiere_perfil(request, db)

    seguidos = ids_seguidos(db, u.id)  # el inicio es de la cuenta: no cambia al cambiar de mascota
    memoria = ids_en_memoria(db)
    autores = (seguidos | {x.id for x in u.mis_perfiles} | ids_oficiales(db)) - memoria  # historias
    # Las páginas siguientes usan la hora de la primera (t) para no repetir ni saltarse publicaciones
    pagina = max(1, min(pagina or 1, CANDIDATOS_INICIO // POR_PAGINA_INICIO))
    ahora = datetime.now()
    desde = datetime.fromtimestamp(t) if t and pagina > 1 and 0 <= ahora.timestamp() - t < 6 * 3600 else ahora
    orden = ordenar_inicio(db, u, p, seguidos, desde)
    tramo = orden[(pagina - 1) * POR_PAGINA_INICIO:pagina * POR_PAGINA_INICIO]
    por_id = {x.id: x for x in consulta_publicaciones(db).filter(Publicacion.id.in_([i for i, _ in tramo])).all()}
    posts = []
    for i, sugerida in tramo:
        if i in por_id:
            por_id[i].sugerida = sugerida  # «Sugerido para ti» con botón de seguir
            posts.append(por_id[i])
    preparar_publicaciones(db, posts, p)
    marcar_vistas(db, u, [x.id for x in posts])
    limpiar_historias(db)
    antes = pagina > 1
    historias = [] if antes else historias_para(db, u, p, autores)

    hoy = date.today()
    proximos = proximos_eventos(db, u, hoy, dias=30, limite=4)
    destacados = anuncios_activos(db, "comercial", 2)
    campanas = anuncios_activos(db, "solidario", 3)
    sugerencias = sugerir_perfiles(db, u, p, seguidos, 5)
    return render(request, db, "feed.html", u, p, posts=posts, ids_sigo=seguidos, proximos=proximos,
                  historias=historias, datos_historias=datos_historias(historias), mostrar_historias=not antes,
                  avisos_cerca=avisos_cercanos(db, p, 3),
                  destacado_lateral=destacados[0] if destacados else None,
                  destacado_feed=destacados[1] if len(destacados) > 1 else None,
                  campanas=campanas, sugerencias=sugerencias, trivia_dia=trivia.pregunta_del_dia(p.especie),
                  tendencias=etiquetas.tendencias(db),
                  siguiente=(f"/?pagina={pagina + 1}&t={int(desde.timestamp())}"
                             if len(orden) > pagina * POR_PAGINA_INICIO else None))


def proximos_eventos(db: Session, u: Usuario, hoy: date, dias: int = 30, limite: int = 6):
    mascotas = mis_mascotas(u)
    ids = [m.id for m in mascotas]
    items = []
    if ids:
        for e in (db.query(Evento).options(selectinload(Evento.mascota))
                  .filter(Evento.perfil_id.in_(ids), Evento.fecha >= hoy,
                          Evento.fecha <= hoy + timedelta(days=dias)).order_by(Evento.fecha, Evento.hora).all()):
            items.append({"fecha": e.fecha, "hora": e.hora, "titulo": e.titulo, "mascota": e.mascota,
                          "tipo": e.tipo, "dias": (e.fecha - hoy).days})
        amigos = (db.query(Perfil).join(Seguimiento, Seguimiento.perfil_id == Perfil.id)
                  .filter(Seguimiento.usuario_id == u.id, Perfil.tipo == "mascota", Perfil.en_memoria.is_(False),
                          Perfil.fecha_nacimiento.isnot(None)).all())
        for m in mascotas + amigos:
            cumple, faltan = proximo_cumpleanos(m.fecha_nacimiento, hoy)
            if cumple and faltan <= dias:
                propio = u.es_dueno(m)
                items.append({"fecha": cumple, "hora": None, "mascota": m, "tipo": "cumpleanos", "dias": faltan,
                              "titulo": f"Cumpleaños de {m.nombre}" + ("" if propio else " (amigo)")})
    items.sort(key=lambda x: (x["fecha"], x["hora"] or ""))
    return items[:limite]


def sugerir_perfiles(db: Session, u: Usuario, p: Perfil, seguidos: set, limite: int):
    mios = {x.id for x in u.mis_perfiles}
    candidatos = (db.query(Perfil).filter(~Perfil.id.in_(seguidos | mios), Perfil.en_memoria.is_(False))
                  .order_by(Perfil.id.desc()).limit(300).all())

    def puntaje(c):
        s = 0
        if p.distrito and c.distrito and normalizar(c.distrito) == normalizar(p.distrito):
            s += 3
        if p.es_mascota and c.es_mascota and c.especie == p.especie:
            s += 1
            if c.raza and p.raza and normalizar(c.raza) == normalizar(p.raza):
                s += 2
        d = distancia_km(p.lat, p.lng, c.lat, c.lng)
        if d is not None and d < 5:
            s += 2
        if c.es_entidad and c.verificada:
            s += 1
        return s + random.random()

    candidatos.sort(key=puntaje, reverse=True)
    return candidatos[:limite]


# Inicio de sesión y registro sirven a los dos portales (misma cuenta, misma seguridad): cambian la
# apariencia, la cuenta demo y a dónde se llega después.

def email_demo(request: Request) -> str:
    return negocios.DEMO_NEGOCIOS_EMAIL if portales.en_negocios(request) else DEMO_EMAIL


def pagina_acceso(request: Request, db: Session, plantilla: str, **ctx):
    hay_demo = db.query(Usuario.id).filter(Usuario.email == email_demo(request)).first() is not None
    base = "negocios/_acceso.html" if portales.en_negocios(request) else "_acceso.html"
    return render(request, db, plantilla, acceso_base=base, hay_demo=hay_demo,
                  proveedores_sociales=social.disponibles(), **ctx)


@app.get("/login", response_class=HTMLResponse)
@app.get("/business/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = ""):
    db = obtener_db(request)
    if usuario_sesion(request, db):
        return RedirectResponse(portales.rp(request, "/"), 303)
    return pagina_acceso(request, db, "login.html", next=siguiente_seguro(next or portales.rp(request, "/")))


def intentos_agotados(request: Request, *reglas) -> bool:
    """Consume un intento en cada regla (ámbito, clave, límite, ventana_seg); True si alguna se pasó."""
    agotado = False
    for ambito, clave, limite, ventana in reglas:
        permitido, _ = seguridad.limitador.consumir(seguridad.Regla(ambito, limite, ventana), clave)
        if not permitido:
            seguridad.registrar("limite_superado", request, ambito=ambito)
            agotado = True
    return agotado


def con_estado(respuesta, codigo: int):
    respuesta.status_code = codigo
    return respuesta


@app.post("/login")
@app.post("/business/login")
async def login(request: Request):
    db = obtener_db(request)
    form = await request.form()
    email = (form.get("email") or "").strip().lower()[:200]
    password = (form.get("password") or "")[:1024]
    destino = siguiente_seguro(form.get("next") or portales.rp(request, "/"))
    if intentos_agotados(request, ("login-ip", seguridad.ip_cliente(request), LIMITE_LOGIN_POR_MINUTO, 60),
                         ("login-cuenta", seguridad.huella(email), LIMITE_LOGIN_POR_MINUTO, 60)):
        return con_estado(pagina_acceso(request, db, "login.html", next=destino, error=seguridad.MENSAJE_LIMITE,
                                        email=email), 429)
    u = db.query(Usuario).filter(Usuario.email == email).first()
    if u:
        correcta = verificar_password(password, u.password_hash)
    else:
        gastar_verificacion(password)  # misma demora: no delata si el correo tiene cuenta
        correcta = False
    if not correcta:
        seguridad.registrar("login_fallido", request, email=seguridad.ocultar_email(email),
                            cuenta="si" if u else "no")
        return con_estado(pagina_acceso(request, db, "login.html", next=destino,
                                        error="Correo o contraseña incorrectos.", email=email), 401)
    if necesita_rehash(u.password_hash):
        u.password_hash = hash_password(password)
        db.commit()
    if not u.correo_verificado:
        seguridad.registrar("login_sin_confirmar", request, usuario=u.id)
        # Un solo correo: si ya tiene un enlace vigente no se manda otro (puede pedirlo con «Reenviar el enlace»).
        # Las cuentas viejas que nunca recibieron uno lo reciben la primera vez que intentan entrar.
        enviado = not enlace_vigente(u) and enviar_verificacion(request, db, u)
        request.session["confirmar"] = u.email
        return pagina_confirmar(request, db, u.email, codigo=403, aviso=(
            "Tu correo aún no está confirmado. " + (
                "Te enviamos un enlace: ábrelo para activar tu cuenta." if enviado else
                "Abre el enlace que te enviamos (revisa también spam o promociones). Si no lo encuentras, pide "
                "otro abajo.")))
    seguridad.registrar("login_ok", request, usuario=u.id)
    iniciar_sesion(request, u)
    return RedirectResponse(destino, 303)


@app.post("/login/demo")
@app.post("/business/login/demo")
def login_demo(request: Request):
    db = obtener_db(request)
    u = db.query(Usuario).filter(Usuario.email == email_demo(request)).first()
    if not u:
        raise HTTPException(404)
    iniciar_sesion(request, u)
    return RedirectResponse(portales.rp(request, "/"), 303)


@app.get("/registro", response_class=HTMLResponse)
@app.get("/business/registro", response_class=HTMLResponse)
def registro_form(request: Request):
    db = obtener_db(request)
    if usuario_sesion(request, db):
        return RedirectResponse(portales.rp(request, "/"), 303)
    return pagina_acceso(request, db, "registro.html", datos={})


CORREO_VALIDO = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}$")


@app.post("/registro")
@app.post("/business/registro")
async def registro(request: Request):
    db = obtener_db(request)
    form = await request.form()
    datos = {"nombre": (form.get("nombre") or "").strip()[:120],
             "email": (form.get("email") or "").strip().lower()[:200]}
    password = form.get("password") or ""
    if intentos_agotados(request, ("registro-ip", seguridad.ip_cliente(request), 5, 3600)):
        return con_estado(pagina_acceso(request, db, "registro.html", datos=datos, error=seguridad.MENSAJE_LIMITE),
                          429)
    error = None
    if len(datos["nombre"]) < 2:
        error = "Escribe tu nombre."
    elif seguridad.error_correo(datos["email"]):
        error = seguridad.error_correo(datos["email"])
    elif seguridad.error_password(password):
        error = seguridad.error_password(password)
    elif password != (form.get("password2") or ""):
        error = "Las contraseñas no coinciden."
    elif db.query(Usuario.id).filter(Usuario.email == datos["email"]).first():
        error = ("Ya existe una cuenta con ese correo. Si es tuya, inicia sesión (si aún no la confirmaste, te "
                 "reenviaremos el enlace) o usa «¿Olvidaste tu contraseña?».")
    if error:
        return pagina_acceso(request, db, "registro.html", datos=datos, error=error)
    u = Usuario(nombre=datos["nombre"], email=datos["email"], password_hash=hash_password(password),
                correo_verificado=False)
    db.add(u)
    db.commit()
    seguridad.registrar("registro", request, usuario=u.id, portal=request.state.portal)
    enviar_verificacion(request, db, u)  # la cuenta se activa al abrir el enlace (verificar_correo)
    request.session.clear()
    request.session["confirmar"] = u.email
    return RedirectResponse(portales.rp(request, "/verificar/pendiente"), 303)


# =================================================================== confirmar el correo
# El registro con contraseña crea la cuenta sin confirmar (Usuario.correo_verificado = False): no se puede entrar
# hasta abrir el enlace que llega al correo. El enlace va firmado (no se guarda), vence en HORAS_VERIFICACION y
# solo abre la sesión la primera vez. Google y Facebook ya verificaron el correo; restablecer la contraseña también
# lo confirma (el enlace llegó a ese correo).

def huella_correo(email: str) -> str:
    """Va en el enlace en lugar del correo (el token va firmado, no cifrado: no debe llevar el correo legible)."""
    return hashlib.sha256(("pawibook-correo:" + email).encode("utf-8")).hexdigest()[:20]


def enlace_vigente(u: Usuario) -> bool:
    """Ya tiene un enlace para confirmar que no venció: no se le manda otro sin que lo pida."""
    return bool(u.verificacion_enviada
                and datetime.now() - u.verificacion_enviada < timedelta(hours=HORAS_VERIFICACION))


def enviar_verificacion(request: Request, db: Session, u: Usuario) -> bool:
    """Envía el enlace para confirmar el correo (máx. 3 por hora por cuenta). True si lo envió."""
    if intentos_agotados(request, ("confirmar-cuenta", f"u:{u.id}", 3, 3600)):
        return False
    portal = "negocios" if portales.en_negocios(request) else "personas"
    base = url_publica()  # nunca la cabecera Host
    token = FIRMA_CORREO.dumps({"u": u.id, "h": huella_correo(u.email), "p": portal})
    enlace = f"{base}/verificar?token={quote(token)}"
    correos.enviar_en_segundo_plano(u.email, *correos.correo_verificacion(
        u.nombre, enlace, HORAS_VERIFICACION, base, negocio=portal == "negocios"))
    if not correos.configurado() and os.getenv("PAWIBOOK_PROXY") != "azure":
        print(f"  [confirmar correo] {enlace}", flush=True)  # solo en tu PC sin Resend, para poder probar (nunca en Azure)
    u.verificacion_enviada = datetime.now()
    db.commit()
    seguridad.registrar("verificacion_enviada", request, usuario=u.id)
    return True


def pagina_confirmar(request: Request, db: Session, email: str, codigo: int = 200, **ctx):
    return sin_cache(con_estado(pagina_acceso(request, db, "verificar_correo.html", email=email,
                                              horas=HORAS_VERIFICACION, **ctx), codigo), True)


@app.get("/verificar/pendiente", response_class=HTMLResponse)
@app.get("/business/verificar/pendiente", response_class=HTMLResponse)
def verificar_pendiente(request: Request):
    db = obtener_db(request)
    return pagina_confirmar(request, db, request.session.get("confirmar") or "")


@app.post("/verificar/reenviar")
@app.post("/business/verificar/reenviar")
async def verificar_reenviar(request: Request):
    db = obtener_db(request)
    email = ((await request.form()).get("email") or "").strip().lower()[:200]
    if intentos_agotados(request, ("confirmar-ip", seguridad.ip_cliente(request), 10, 3600)):
        return pagina_confirmar(request, db, email, codigo=429, error=seguridad.MENSAJE_LIMITE)
    u = db.query(Usuario).filter(Usuario.email == email).first() if email else None
    if u and not u.correo_verificado and not seguridad.error_correo(email):
        enviar_verificacion(request, db, u)  # lo pidió: se envía aunque el anterior siga vigente
    request.session["confirmar"] = email
    # Misma respuesta haya o no una cuenta pendiente: no sirve para averiguar qué correos están registrados.
    return pagina_confirmar(request, db, email, aviso="Si hay una cuenta pendiente con ese correo, te enviamos un "
                                                      "enlace nuevo. Revisa también la carpeta de spam.")


@app.get("/verificar", response_class=HTMLResponse)
def verificar_correo(request: Request, token: str = ""):
    db = obtener_db(request)
    try:
        datos = FIRMA_CORREO.loads(token, max_age=HORAS_VERIFICACION * 3600) if 0 < len(token) <= 600 else None
    except BadSignature:  # firma alterada o vencida
        datos = None
    u = db.get(Usuario, datos.get("u")) if isinstance(datos, dict) and isinstance(datos.get("u"), int) else None
    if not u or not secrets.compare_digest(huella_correo(u.email), str(datos.get("h", ""))):
        seguridad.registrar("verificacion_invalida", request)
        return pagina_confirmar(request, db, "", codigo=400, error=(
            "El enlace no es válido o ya venció. Inicia sesión con tu correo y contraseña y te enviaremos uno "
            "nuevo."))
    if u.correo_verificado:  # el enlace solo abre la sesión la primera vez
        flash(request, "Tu correo ya está confirmado. Inicia sesión con tu contraseña.")
        return sin_cache(RedirectResponse("/login", 303), True)
    u.correo_verificado = True
    db.commit()
    seguridad.registrar("correo_verificado", request, usuario=u.id)
    iniciar_sesion(request, u)
    if datos.get("p") == "negocios":
        return sin_cache(saltar_a(request, "negocios", "/perfil/nuevo?bienvenida=1"), True)
    flash(request, "¡Listo! Confirmaste tu correo y tu cuenta ya está activa.")
    return sin_cache(RedirectResponse("/perfil/nuevo?bienvenida=1", 303), True)


@app.post("/logout")
@app.post("/business/logout")
def logout(request: Request):
    db = obtener_db(request)
    push.olvidar_al_salir(request, db, usuario_sesion(request, db))  # este navegador deja de recibir sus avisos
    request.session.clear()
    return RedirectResponse(portales.rp(request, "/"), 303)


@app.get("/logout")
def logout_get():
    # Cerrar sesión cambia datos: solo por POST (un enlace en otra web no puede sacarte de tu cuenta).
    return RedirectResponse("/", 303)


# =================================================================== salto entre portales

def saltar_a(request: Request, portal: str, a: str):
    """Lleva al otro portal. Si tiene otra dirección, abre la sesión allá con un pase de un solo uso."""
    ruta = siguiente_seguro(a)
    if portal == "negocios":
        base = portales.base_negocios(request)
        if base is None:  # Negocios vive en /business de este mismo host: la sesión ya es la misma
            return RedirectResponse(portales.PREFIJO + ruta, 303)
    else:
        base = portales.base_personas(request)
        if not base:
            return RedirectResponse(ruta, 303)
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    if not u:
        return RedirectResponse(base + ruta, 303)
    pase = portales.crear_pase(u.id, u.version_sesion or 0, seguridad.ip_cliente(request), ruta)
    return RedirectResponse(f"{base}/entrar?pase={quote(pase)}", 303)


@app.get("/ir/business")
def ir_a_negocios(request: Request, a: str = "/"):
    return saltar_a(request, "negocios", a)


@app.get("/business/ir/personas")
def ir_a_personas(request: Request, a: str = "/"):
    return saltar_a(request, "personas", a)


@app.get("/entrar")
@app.get("/business/entrar")
def entrar_con_pase(request: Request, pase: str = ""):
    """Recibe el pase del otro portal: abre la sesión y lleva a la página pedida (sin el pase en la URL)."""
    db = obtener_db(request)
    datos = portales.canjear_pase(pase, seguridad.ip_cliente(request))
    destino = "/"
    if datos:
        u = db.get(Usuario, datos.get("u"))
        if u and (u.version_sesion or 0) == datos.get("v"):
            iniciar_sesion(request, u)
            destino = siguiente_seguro(datos.get("a"))
            seguridad.registrar("cambio_de_portal", request, usuario=u.id, portal=request.state.portal)
    else:
        seguridad.registrar("pase_rechazado", request)
    respuesta = RedirectResponse(portales.rp(request, destino), 303)
    respuesta.headers["Referrer-Policy"] = "no-referrer"
    return respuesta


# =================================================================== entrar con Google o Facebook (social.py)

def volver_al_login(request: Request, portal: str, texto: str):
    """El aviso se muestra en este host (las cookies son de cada host: en el de Negocios no se vería)."""
    flash(request, texto, "error")
    return RedirectResponse(portales.PREFIJO + "/login" if portal == "negocios" and not portales.url_negocios_configurada()
                            else "/login", 303)


@app.get("/auth/{proveedor}")
def auth_inicio(request: Request, proveedor: str, portal: str = "personas", next: str = ""):
    if not social.configurado(proveedor):
        raise HTTPException(404)
    base = url_publica()
    # El proveedor regresa a la dirección pública: el "state" debe quedar en la cookie de ese mismo host.
    if urlsplit(base).netloc.lower() != (request.headers.get("host") or "").lower():
        consulta = urlencode({"portal": portal, "next": next})
        return RedirectResponse(f"{base}/auth/{proveedor}?{consulta}", 303)
    if intentos_agotados(request, ("social-ip", seguridad.ip_cliente(request), 20, 60)):
        raise HTTPException(429)
    estado, verificador = secrets.token_urlsafe(32), social.nuevo_verificador()
    request.session["oauth"] = {"p": proveedor, "estado": estado, "v": verificador,
                                "portal": "negocios" if portal == "negocios" else "personas",
                                "next": siguiente_seguro(next) if next else ""}
    return RedirectResponse(social.url_autorizacion(proveedor, f"{base}/auth/{proveedor}/callback", estado,
                                                    verificador), 303)


@app.get("/auth/{proveedor}/callback")
def auth_regreso(request: Request, proveedor: str, code: str = "", state: str = "", error: str = ""):
    db = obtener_db(request)
    datos = request.session.pop("oauth", None) or {}
    portal = datos.get("portal", "personas")
    nombre = social.PROVEEDORES.get(proveedor, {}).get("nombre", proveedor)
    if (not social.configurado(proveedor) or datos.get("p") != proveedor or not state
            or not secrets.compare_digest(str(state), str(datos.get("estado", "")))):
        seguridad.registrar("social_estado_invalido", request, proveedor=proveedor[:20])
        return volver_al_login(request, portal, "No pudimos verificar el inicio de sesión. Inténtalo otra vez.")
    if error or not code:
        return volver_al_login(request, portal, f"No se completó el inicio de sesión con {nombre}.")
    if intentos_agotados(request, ("social-regreso-ip", seguridad.ip_cliente(request), 10, 60)):
        return volver_al_login(request, portal, seguridad.MENSAJE_LIMITE)
    try:
        perfil = social.obtener_perfil(proveedor, code, f"{url_publica()}/auth/{proveedor}/callback", datos["v"])
    except social.ErrorSocial as e:
        return volver_al_login(request, portal, str(e))
    email = perfil["email"].strip().lower()[:200]
    sujeto = perfil["sujeto"][:255]
    if not sujeto or not CORREO_VALIDO.match(email) or email.endswith("@pawibook.demo"):
        return volver_al_login(request, portal, f"{nombre} no nos dio un correo válido para tu cuenta.")

    vinculo = db.query(CuentaSocial).filter(CuentaSocial.proveedor == proveedor,
                                            CuentaSocial.sujeto == sujeto).first()
    u = vinculo.usuario if vinculo else db.query(Usuario).filter(Usuario.email == email).first()
    nuevo = u is None
    if nuevo:
        u = Usuario(nombre=(perfil["nombre"].strip() or email.split("@")[0])[:120], email=email,
                    password_hash=hash_password(secrets.token_urlsafe(32)))
        db.add(u)
        db.flush()
    elif (not vinculo and not u.es_admin
          and not db.query(CuentaSocial.id).filter(CuentaSocial.usuario_id == u.id).first()):
        # Primera vez que esta cuenta (creada con contraseña) entra con Google o Facebook. Pawibook no verificaba
        # el correo al registrarse, así que alguien pudo crearla con un correo ajeno: el proveedor acaba de
        # probar quién es el dueño, y se cierra cualquier otra sesión y se cambia la contraseña.
        u.password_hash = hash_password(secrets.token_urlsafe(32))
        u.version_sesion = (u.version_sesion or 0) + 1
        seguridad.registrar("social_primer_vinculo", request, usuario=u.id, proveedor=proveedor)
    if not vinculo:
        db.add(CuentaSocial(usuario_id=u.id, proveedor=proveedor, sujeto=sujeto, email=email))
    u.correo_verificado = True  # el proveedor solo entrega correos verificados (social.py)
    db.commit()
    seguridad.registrar("registro" if nuevo else "login_ok", request, usuario=u.id, via=proveedor)
    if nuevo:
        correo = (correos.correo_bienvenida_negocio(u.nombre, url_publica_negocios()) if portal == "negocios"
                  else correos.correo_bienvenida(u.nombre, url_publica()))
        correos.enviar_en_segundo_plano(u.email, *correo)
    iniciar_sesion(request, u)
    if portal == "negocios":
        return saltar_a(request, "negocios", "/perfil/nuevo?bienvenida=1" if nuevo else "/")
    return RedirectResponse("/perfil/nuevo?bienvenida=1" if nuevo else (datos.get("next") or "/"), 303)


# =================================================================== privacidad

@app.get("/privacidad", response_class=HTMLResponse)
def privacidad(request: Request):
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    return render(request, db, "privacidad.html", u, perfil_activo(u, db) if u else None,
                  contacto=correos.CORREO_PAWIBOOK,
                  sitio=url_publica(), proveedores_sociales=social.disponibles())


# =================================================================== cuenta y contraseña

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_vigente(db: Session, token: str) -> Optional[TokenRecuperacion]:
    if not token or len(token) > 200:
        return None
    t = (db.query(TokenRecuperacion)
         .filter(TokenRecuperacion.token_hash == hash_token(token), TokenRecuperacion.usado.is_(None),
                 TokenRecuperacion.expira > datetime.now()).first())
    return t if t and t.usuario else None


def sin_cache(respuesta, sin_referer: bool = False):
    """Páginas con datos de acceso: que el navegador no las guarde ni filtre el token en el Referer.
    «same-origin» y no «no-referrer»: con no-referrer los formularios de la página mandan «Origin: null» y la
    protección de origen (seguridad.es_origen_ajeno) los rechaza; same-origin no manda nada a otros sitios."""
    respuesta.headers["Cache-Control"] = "no-store"
    if sin_referer:
        respuesta.headers["Referrer-Policy"] = "same-origin"
    return respuesta


def avisar_cambio_password(u: Usuario):
    correos.enviar_en_segundo_plano(u.email, *correos.correo_password_cambiada(u.nombre, url_publica()))


@app.get("/recuperar", response_class=HTMLResponse)
def recuperar_form(request: Request):
    db = obtener_db(request)
    return render(request, db, "recuperar.html", correo_activo=correos.configurado())


@app.post("/recuperar")
async def recuperar(request: Request):
    db = obtener_db(request)
    form = await request.form()
    email = (form.get("email") or "").strip().lower()[:200]
    if intentos_agotados(request, ("recuperar-ip", seguridad.ip_cliente(request), 5, 3600),
                         ("recuperar-cuenta", seguridad.huella(email), 3, 3600)):
        return con_estado(render(request, db, "recuperar.html", correo_activo=correos.configurado(),
                                 error=seguridad.MENSAJE_LIMITE, email=email), 429)
    u = db.query(Usuario).filter(Usuario.email == email).first() if email else None
    if u and not es_cuenta_demo(u) and correos.es_destino_entregable(u.email):
        ahora = datetime.now()
        # Un enlace nuevo anula los anteriores que no se usaron.
        db.query(TokenRecuperacion).filter(TokenRecuperacion.usuario_id == u.id, TokenRecuperacion.usado.is_(None)
                                           ).update({"usado": ahora}, synchronize_session=False)
        token = secrets.token_urlsafe(32)
        db.add(TokenRecuperacion(usuario_id=u.id, token_hash=hash_token(token), ip=seguridad.ip_cliente(request),
                                 expira=ahora + timedelta(minutes=MINUTOS_RECUPERACION)))
        db.commit()
        base = url_publica()
        enlace = f"{base}/restablecer?token={quote(token)}"
        correos.enviar_en_segundo_plano(u.email, *correos.correo_recuperacion(u.nombre, enlace,
                                                                              MINUTOS_RECUPERACION, base))
        seguridad.registrar("recuperacion_solicitada", request, usuario=u.id)
    else:
        seguridad.registrar("recuperacion_sin_cuenta", request, email=seguridad.ocultar_email(email))
    # Misma respuesta exista o no la cuenta: no se puede usar para averiguar qué correos están registrados.
    return render(request, db, "recuperar.html", correo_activo=correos.configurado(), enviado=True, email=email)


@app.get("/restablecer", response_class=HTMLResponse)
def restablecer_form(request: Request, token: str = ""):
    db = obtener_db(request)
    vigente = token_vigente(db, token) is not None
    return sin_cache(render(request, db, "restablecer.html", token=token if vigente else "", valido=vigente), True)


@app.post("/restablecer")
async def restablecer(request: Request):
    db = obtener_db(request)
    form = await request.form()
    token = form.get("token") or ""
    password = form.get("password") or ""
    if intentos_agotados(request, ("restablecer-ip", seguridad.ip_cliente(request), 10, 900)):
        return sin_cache(con_estado(render(request, db, "restablecer.html", token=token, valido=True,
                                           error=seguridad.MENSAJE_LIMITE), 429), True)
    t = token_vigente(db, token)
    if not t:
        return sin_cache(render(request, db, "restablecer.html", token="", valido=False), True)
    u = t.usuario
    error = seguridad.error_password(password)
    if not error and password != (form.get("password2") or ""):
        error = "Las contraseñas no coinciden."
    if not error and verificar_password(password, u.password_hash):
        error = "La nueva contraseña debe ser distinta de la actual."
    if error:
        return sin_cache(render(request, db, "restablecer.html", token=token, valido=True, error=error), True)
    ahora = datetime.now()
    u.password_hash = hash_password(password)
    u.version_sesion = (u.version_sesion or 0) + 1  # cierra todas las sesiones abiertas
    u.correo_verificado = True  # el enlace llegó a su correo: queda confirmado
    db.query(TokenRecuperacion).filter(TokenRecuperacion.usuario_id == u.id, TokenRecuperacion.usado.is_(None)
                                       ).update({"usado": ahora}, synchronize_session=False)
    db.commit()
    seguridad.registrar("recuperacion_completada", request, usuario=u.id)
    avisar_cambio_password(u)
    request.session.clear()
    flash(request, "Listo, tu contraseña cambió. Ya puedes iniciar sesión con la nueva.")
    return RedirectResponse("/login", 303)


@app.get("/cuenta", response_class=HTMLResponse)
def cuenta(request: Request):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    return sin_cache(render(request, db, "cuenta.html", u, perfil_activo(u, db), es_demo=es_cuenta_demo(u),
                            correo_activo=correos.configurado()))


@app.post("/cuenta/password")
async def cambiar_password(request: Request):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    p = perfil_activo(u, db)
    form = await request.form()

    def con_error(texto, codigo=400):
        return sin_cache(con_estado(render(request, db, "cuenta.html", u, p, es_demo=es_cuenta_demo(u),
                                           correo_activo=correos.configurado(), error=texto), codigo))

    if es_cuenta_demo(u):
        return con_error("La cuenta demo es compartida: su contraseña no se puede cambiar.", 403)
    if intentos_agotados(request, ("cambio-password", f"u:{u.id}", 10, 900)):
        return con_error(seguridad.MENSAJE_LIMITE, 429)
    actual = (form.get("actual") or "")[:1024]
    nueva = form.get("password") or ""
    if not verificar_password(actual, u.password_hash):
        seguridad.registrar("cambio_password_fallido", request, usuario=u.id)
        return con_error("La contraseña actual no es correcta.")
    error = seguridad.error_password(nueva)
    if not error and nueva != (form.get("password2") or ""):
        error = "Las contraseñas nuevas no coinciden."
    if not error and nueva == actual:
        error = "La nueva contraseña debe ser distinta de la actual."
    if error:
        return con_error(error)
    u.password_hash = hash_password(nueva)
    u.version_sesion = (u.version_sesion or 0) + 1  # las demás sesiones se cierran...
    db.commit()
    request.session["ver"] = u.version_sesion  # ...y esta sigue abierta
    seguridad.registrar("password_cambiada", request, usuario=u.id)
    avisar_cambio_password(u)
    flash(request, "Contraseña actualizada. Cerramos tu sesión en los demás dispositivos.")
    return RedirectResponse("/cuenta", 303)


@app.post("/cuenta/familia")
async def cambiar_apellido(request: Request):
    """Apellido con el que se muestran las mascotas de la cuenta («Familia Pérez»); vacío = no mostrarlo."""
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    if es_cuenta_demo(u):
        flash(request, "La cuenta demo es compartida: su apellido no se puede cambiar.", "error")
        return RedirectResponse("/cuenta", 303)
    apellido, error = limpiar_apellido((await request.form()).get("apellido"))
    if error:
        flash(request, error, "error")
        return RedirectResponse("/cuenta#familia", 303)
    u.apellido = apellido
    db.commit()
    flash(request, f"Listo: tus mascotas se verán como «Familia {apellido}»." if apellido
          else "Listo: tus mascotas ya no mostrarán el apellido de tu familia.")
    return RedirectResponse("/cuenta#familia", 303)


@app.post("/cuenta/eliminar")
async def eliminar_cuenta(request: Request):
    """La persona borra su cuenta y todos sus datos. Pide escribir ELIMINAR y la contraseña actual."""
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    p = perfil_activo(u, db)
    form = await request.form()

    def con_error(texto, codigo=400):
        return sin_cache(con_estado(render(request, db, "cuenta.html", u, p, es_demo=es_cuenta_demo(u),
                                           correo_activo=correos.configurado(), error_eliminar=texto), codigo))

    if es_cuenta_demo(u):
        return con_error("La cuenta demo es compartida: no se puede eliminar.", 403)
    if u.es_admin:  # también es dueña de la cuenta oficial «Pawibook»
        return con_error("La cuenta administradora no se puede eliminar desde aquí.", 403)
    if intentos_agotados(request, ("eliminar-cuenta", f"u:{u.id}", 5, 900)):
        return con_error(seguridad.MENSAJE_LIMITE, 429)
    if (form.get("confirmar") or "").strip().upper() != "ELIMINAR":
        return con_error("Escribe ELIMINAR (en mayúsculas o minúsculas) para confirmar.")
    if not verificar_password((form.get("password") or "")[:1024], u.password_hash):
        seguridad.registrar("eliminar_cuenta_fallido", request, usuario=u.id)
        return con_error("La contraseña no es correcta.")
    uid, email, nombre = u.id, u.email, u.nombre
    familia.transferir_al_borrar(db, u)  # las mascotas con otros dueños pasan al más antiguo, no se borran
    db.refresh(u)
    for pf in list(u.perfiles):  # sus fotos, publicaciones, historias, catálogo, adopciones y anuncios
        borrar_perfil(db, u, pf)
    for (foto,) in db.query(ReportePerdido.foto).filter(ReportePerdido.usuario_id == uid):
        borrar_archivo(foto)
    # Lo demás de la cuenta (avisos, seguimientos, solicitudes, Google/Facebook, enlaces) lo borra la base en cascada
    db.refresh(u)  # su lista de perfiles ya está vacía: que no intente borrarlos otra vez
    db.delete(u)
    db.commit()
    seguridad.registrar("cuenta_eliminada", request, usuario=uid)
    correos.enviar_en_segundo_plano(email, *correos.correo_cuenta_eliminada(nombre, url_publica()))
    request.session.clear()
    flash(request, "Tu cuenta y todos sus datos se eliminaron. Gracias por haber sido parte de Pawibook 🐾")
    return RedirectResponse("/", 303)


@app.post("/cuenta/cerrar-sesiones")
def cerrar_otras_sesiones(request: Request):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    if es_cuenta_demo(u):
        flash(request, "La cuenta demo es compartida: no se pueden cerrar sus sesiones.", "error")
        return RedirectResponse("/cuenta", 303)
    u.version_sesion = (u.version_sesion or 0) + 1
    db.commit()
    request.session["ver"] = u.version_sesion
    seguridad.registrar("sesiones_cerradas", request, usuario=u.id)
    flash(request, "Cerramos tu sesión en todos los demás dispositivos.")
    return RedirectResponse("/cuenta", 303)


# =================================================================== publicaciones

async def crear_publicacion(db: Session, autor: Perfil, form) -> Optional[str]:
    """Publica como `autor` (mascota o negocio). Devuelve el error para mostrar, o None."""
    texto = (form.get("texto") or "").strip()[:3000]
    try:
        imagen = await guardar_imagen(form.get("imagen"), "posts", 1600)
    except ValueError as e:
        return str(e)
    if not texto and not imagen:
        return "Escribe algo o agrega una foto."
    post = Publicacion(perfil_id=autor.id, texto=texto, imagen=imagen)
    db.add(post)
    db.flush()
    etiquetas.al_publicar(db, post, autor)  # hashtags y avisos a los etiquetados
    db.commit()
    return None


@app.post("/publicar")
async def publicar(request: Request):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    form = await request.form()
    if apartar_envio(db, u, form) is not None:  # la misma publicación otra vez
        return RedirectResponse(volver(request), 303)
    error = await crear_publicacion(db, p, form)
    if error:
        db.rollback()
    flash(request, error or "¡Publicado!", "error" if error else "ok")
    return RedirectResponse(volver(request), 303)


@app.post("/publicacion/{pid}/eliminar")
def eliminar_publicacion(request: Request, pid: int):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    post = db.get(Publicacion, pid)
    if not post or post.perfil_id not in {x.id for x in u.mis_perfiles}:
        raise HTTPException(404)
    borrar_archivo(post.imagen)
    db.delete(post)
    db.commit()
    flash(request, "Publicación eliminada.")
    return RedirectResponse(volver(request), 303)


@app.post("/api/publicacion/{pid}/like")
def like(request: Request, pid: int):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    post = db.get(Publicacion, pid)
    if not post:
        raise HTTPException(404)
    existente = db.query(MeGusta).filter(MeGusta.publicacion_id == pid, MeGusta.perfil_id == p.id).first()
    if existente:
        db.delete(existente)
        activo = False
    else:
        db.add(MeGusta(publicacion_id=pid, perfil_id=p.id))
        activo = True
        notificar(db, post.perfil_id, "like", f"A {p.nombre} le gusta tu publicación.", f"/p/{post.autor.handle}#post-{pid}",
                  actor_id=p.id, clave=f"like:{pid}:{p.id}")
    db.commit()
    total = db.query(func.count(MeGusta.id)).filter(MeGusta.publicacion_id == pid).scalar()
    return {"me_gusta": activo, "total": total}


@app.post("/api/publicacion/{pid}/comentar")
async def comentar(request: Request, pid: int):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    post = db.get(Publicacion, pid)
    if not post:
        raise HTTPException(404)
    try:
        body = await request.json()
    except ValueError:
        body = None
    texto = body.get("texto") if isinstance(body, dict) else None
    texto = (texto if isinstance(texto, str) else "").strip()[:1000]
    if not texto:
        raise HTTPException(400, "El comentario está vacío.")
    c = Comentario(publicacion_id=pid, perfil_id=p.id, texto=texto)
    db.add(c)
    db.flush()
    notificar(db, post.perfil_id, "comentario", f"{p.nombre} comentó: “{texto[:80]}”",
              f"/p/{post.autor.handle}#post-{pid}", actor_id=p.id)
    etiquetas.al_comentar(db, c, post, p)
    db.commit()
    return {"id": c.id, "texto": texto, "autor": p.nombre, "handle": p.handle,
            "html": str(enlazar_texto(texto, etiquetas.menciones_validas(db, [texto]))),  # escapado en el servidor
            "avatar": str(avatar(p, 32)), "hace": "ahora"}


@app.post("/api/comentario/{cid}/eliminar")
def eliminar_comentario(request: Request, cid: int):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    c = db.get(Comentario, cid)
    if not c:
        raise HTTPException(404)
    mios = {x.id for x in u.mis_perfiles}
    post = db.get(Publicacion, c.publicacion_id)
    if c.perfil_id not in mios and (not post or post.perfil_id not in mios):
        raise HTTPException(403)
    db.delete(c)
    db.commit()
    return {"ok": True}


def enlace_publicacion(post: Publicacion, destinatario_id: int) -> str:
    """Enlace de un aviso sobre `post`: el negocio dueño lo abre en Pawibook Negocios; los demás, en el perfil."""
    if post.perfil_id == destinatario_id and post.autor.es_entidad:
        return f"{portales.PREFIJO}/publicaciones#post-{post.id}"
    return f"/p/{post.autor.handle}#post-{post.id}"


def alternar_corazon_comentario(db: Session, c: Comentario, p: Perfil) -> bool:
    """Da o quita el corazón de `p` a un comentario (avisa a su autor la primera vez). Devuelve si quedó dado."""
    existente = (db.query(MeGustaComentario)
                 .filter(MeGustaComentario.comentario_id == c.id, MeGustaComentario.perfil_id == p.id).first())
    if existente:
        db.delete(existente)
        db.commit()
        return False
    db.add(MeGustaComentario(comentario_id=c.id, perfil_id=p.id))
    post = db.get(Publicacion, c.publicacion_id)
    notificar(db, c.perfil_id, "like", f"A {p.nombre} le encantó tu comentario: “{c.texto[:60]}”",
              enlace_publicacion(post, c.perfil_id), actor_id=p.id, clave=f"corazon-comentario:{c.id}:{p.id}")
    try:
        db.commit()
    except IntegrityError:  # dos clics a la vez: el corazón ya quedó dado
        db.rollback()
    return True


@app.post("/api/comentario/{cid}/corazon")
def corazon_comentario(request: Request, cid: int):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    c = db.get(Comentario, cid)
    if not c:
        raise HTTPException(404)
    activo = alternar_corazon_comentario(db, c, p)
    total = db.query(func.count(MeGustaComentario.id)).filter(MeGustaComentario.comentario_id == cid).scalar()
    return {"corazon": activo, "total": total}


# =================================================================== historias
# Fotos que duran 24 horas arriba del inicio. Las ven las cuentas con sesión, como el resto del inicio; al
# vencer se borran con su foto. Quien la publica ve quiénes la vieron y quiénes le dieron corazón.

DURACION_HISTORIA = timedelta(hours=24)
MAX_HISTORIAS_DIA = 20  # por perfil, cada 24 horas
_limpieza_historias = {"ultima": 0.0}


def limpiar_historias(db: Session, forzar: bool = False):
    """Borra las historias vencidas junto con su foto (como máximo cada 10 minutos)."""
    ahora = datetime.now()
    if not forzar and ahora.timestamp() - _limpieza_historias["ultima"] < 600:
        return
    _limpieza_historias["ultima"] = ahora.timestamp()
    vencidas = db.query(Historia).filter(Historia.expira <= ahora).limit(500).all()
    for h in vencidas:
        borrar_archivo(h.imagen)
        db.delete(h)
    if vencidas:
        db.commit()


async def crear_historia(db: Session, autor: Perfil, form) -> Optional[str]:
    """Sube una historia como `autor` (mascota o negocio). Devuelve el error para mostrar, o None."""
    archivo = form.get("imagen")
    ahora = datetime.now()
    recientes = db.query(func.count(Historia.id)).filter(
        Historia.perfil_id == autor.id, Historia.creado > ahora - DURACION_HISTORIA).scalar()
    if recientes >= MAX_HISTORIAS_DIA:
        if hasattr(archivo, "close"):
            await archivo.close()
        return f"Puedes subir hasta {MAX_HISTORIAS_DIA} historias cada 24 horas."
    try:
        imagen = await guardar_imagen(archivo, "historias", 1440)
    except ValueError as e:
        return str(e)
    if not imagen:
        return "Elige una foto para tu historia."
    texto = form.get("texto")
    texto = " ".join(texto.split())[:150] if isinstance(texto, str) else ""
    db.add(Historia(perfil_id=autor.id, imagen=imagen, texto=texto, creado=ahora, expira=ahora + DURACION_HISTORIA))
    db.commit()
    return None


def historias_para(db: Session, u: Usuario, p: Perfil, autores: set) -> list:
    """Historias vigentes de `autores` agrupadas por perfil, para la barra del inicio.

    Orden: la mascota activa primero, luego quienes tienen historias sin ver (la más nueva antes) y al final las
    ya vistas. En las propias se agrega quiénes las vieron."""
    lista = (db.query(Historia).options(selectinload(Historia.autor))
             .filter(Historia.perfil_id.in_(autores), Historia.expira > datetime.now())
             .order_by(Historia.creado, Historia.id).all())
    if not lista:
        return []
    mias = {x.id for x in u.mis_perfiles}
    vistas = {}  # vistas de la cuenta (con cualquiera de sus mascotas): historia_id -> le dio corazón
    for hid, me_gusta in db.query(VistaHistoria.historia_id, VistaHistoria.me_gusta).filter(
            VistaHistoria.perfil_id.in_(mias), VistaHistoria.historia_id.in_([h.id for h in lista])):
        vistas[hid] = vistas.get(hid, False) or bool(me_gusta)
    propias = [h.id for h in lista if h.perfil_id in mias]
    vieron = {}
    if propias:
        for v in (db.query(VistaHistoria).options(selectinload(VistaHistoria.perfil))
                  .filter(VistaHistoria.historia_id.in_(propias)).order_by(VistaHistoria.creado.desc())):
            vieron.setdefault(v.historia_id, []).append(v)
    grupos = {}
    for h in lista:
        h.mia = h.perfil_id in mias
        h.vista = h.mia or h.id in vistas
        h.me_gusta = bool(vistas.get(h.id))
        h.vieron = vieron.get(h.id, [])
        grupos.setdefault(h.perfil_id, []).append(h)
    resultado = [{"autor": hs[0].autor, "historias": hs, "mia": hs[0].mia, "vista": all(h.vista for h in hs)}
                 for hs in grupos.values()]
    resultado.sort(key=lambda g: (g["autor"].id != p.id, g["vista"], -g["historias"][-1].creado.timestamp()))
    return resultado


def datos_historias(grupos: list) -> list:
    """Lo que usa el visor de historias (pawibook.js). Los textos se pintan con textContent."""
    datos = []
    for g in grupos:
        historias = []
        for h in g["historias"]:
            d = {"id": h.id, "imagen": h.imagen, "texto": h.texto or "", "hace": hace(h.creado),
                 "vista": h.vista, "me_gusta": h.me_gusta}
            if h.mia:
                d["vieron"] = [{"nombre": v.perfil.nombre, "corazon": bool(v.me_gusta)} for v in h.vieron[:200]]
                d["vistas"] = len(h.vieron)
            historias.append(d)
        datos.append({"perfil": g["autor"].id, "nombre": g["autor"].nombre, "handle": g["autor"].handle,
                      "mia": g["mia"], "historias": historias})
    return datos


def borrar_historia(db: Session, u: Usuario, hid: int) -> bool:
    h = db.get(Historia, hid)
    if not h or h.perfil_id not in {x.id for x in u.mis_perfiles}:
        return False
    borrar_archivo(h.imagen)
    db.delete(h)
    db.commit()
    return True


def historia_vigente(db: Session, hid: int) -> Historia:
    h = db.get(Historia, hid)
    if not h or h.expira <= datetime.now():
        raise HTTPException(404, "Esta historia ya no está disponible.")
    return h


def vista_de(db: Session, h: Historia, u: Usuario, p: Perfil) -> VistaHistoria:
    """La vista de la cuenta (una sola aunque tenga varias mascotas); si no hay, se crea con la mascota activa."""
    v = db.query(VistaHistoria).filter(VistaHistoria.historia_id == h.id,
                                       VistaHistoria.perfil_id.in_([x.id for x in u.mis_perfiles])).first()
    if not v:
        v = VistaHistoria(historia_id=h.id, perfil_id=p.id, me_gusta=False)
        db.add(v)
    return v


@app.post("/historias")
async def subir_historia(request: Request):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    error = await crear_historia(db, p, await request.form())
    flash(request, error or "¡Historia publicada! Se verá durante 24 horas.", "error" if error else "ok")
    return RedirectResponse("/", 303)


@app.post("/historia/{hid}/eliminar")
def eliminar_historia(request: Request, hid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    if not borrar_historia(db, u, hid):
        raise HTTPException(404)
    flash(request, "Historia eliminada.")
    return RedirectResponse("/", 303)


@app.post("/api/historia/{hid}/vista")
def ver_historia(request: Request, hid: int):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    h = historia_vigente(db, hid)
    if not u.es_dueno(h.autor):  # las vistas propias no cuentan
        vista_de(db, h, u, p)
        try:
            db.commit()
        except IntegrityError:  # otra pestaña la registró al mismo tiempo
            db.rollback()
    return {"ok": True}


@app.post("/api/historia/{hid}/corazon")
def corazon_historia(request: Request, hid: int):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    h = historia_vigente(db, hid)
    if u.es_dueno(h.autor):
        raise HTTPException(400, "Es tu propia historia.")
    v = vista_de(db, h, u, p)
    v.me_gusta = not v.me_gusta
    if v.me_gusta:
        enlace = f"{portales.PREFIJO}/publicaciones#historias" if h.autor.es_entidad else "/"
        notificar(db, h.perfil_id, "like", f"A {p.nombre} le encantó tu historia.", enlace,
                  actor_id=p.id, clave=f"historia:{h.id}:{p.id}")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Intenta de nuevo.")
    return {"me_gusta": v.me_gusta}


# =================================================================== perfiles

def consulta_fotos(db: Session, perfil_id: int):
    """Fotos publicadas por un perfil (las de sus publicaciones), de la más nueva a la más antigua."""
    return (db.query(Publicacion.id, Publicacion.imagen)
            .filter(Publicacion.perfil_id == perfil_id, Publicacion.imagen.isnot(None), Publicacion.imagen != "")
            .order_by(Publicacion.id.desc()))


def perfil_visible(db: Session, handle: str, u: Optional[Usuario]) -> Perfil:
    perfil = db.query(Perfil).filter(Perfil.handle == handle).first()
    if not perfil or (perfil.en_memoria and not (u and u.es_dueno(perfil))):
        raise HTTPException(404)  # una mascota en memoria solo la ve su dueño
    return perfil


FOTOS_POR_PAGINA = 60


@app.get("/p/{handle}/fotos", response_class=HTMLResponse)
def ver_fotos(request: Request, handle: str, antes: Optional[int] = None):
    """Todas las fotos de un perfil («Ver todas» de la tarjeta de fotos), de a FOTOS_POR_PAGINA."""
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    p = perfil_activo(u, db) if u else None
    perfil = perfil_visible(db, handle, u)
    q = consulta_fotos(db, perfil.id)
    total = q.count()
    if antes:
        q = q.filter(Publicacion.id < antes)
    fotos = q.limit(FOTOS_POR_PAGINA).all()
    return render(request, db, "fotos.html", u, p, pf=perfil, fotos=fotos, total=total,
                  mas_antiguo=fotos[-1].id if len(fotos) == FOTOS_POR_PAGINA else None)


@app.get("/p/{handle}", response_class=HTMLResponse)
def ver_perfil(request: Request, handle: str, antes: Optional[int] = None):
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    p = perfil_activo(u, db) if u else None
    perfil = perfil_visible(db, handle, u)
    q = consulta_publicaciones(db).filter(Publicacion.perfil_id == perfil.id)
    if antes:
        q = q.filter(Publicacion.id < antes)
    posts = preparar_publicaciones(db, q.order_by(Publicacion.id.desc()).limit(20).all(), p)
    seguidores = db.query(func.count(Seguimiento.id)).filter(Seguimiento.perfil_id == perfil.id).scalar()
    # "siguiendo" es de la familia dueña de la mascota (seguir es de la cuenta)
    siguiendo_n = (db.query(func.count(Seguimiento.id)).filter(Seguimiento.usuario_id == perfil.usuario_id).scalar()
                   if perfil.es_mascota else None)
    lo_sigo = bool(u and db.query(Seguimiento.id).filter(
        Seguimiento.usuario_id == u.id, Seguimiento.perfil_id == perfil.id).first())
    es_mio = bool(u and u.es_dueno(perfil))
    cumple, faltan = proximo_cumpleanos(perfil.fecha_nacimiento) if perfil.es_mascota else (None, None)
    compatible = bool(p and not es_mio and es_compatible(p, perfil))
    interes_enviado = bool(compatible and db.query(InteresPareja.id).filter(
        InteresPareja.de_id == p.id, InteresPareja.para_id == perfil.id).first())
    anuncios, productos, en_adopcion = [], [], []
    if perfil.es_entidad:
        anuncios = (db.query(Anuncio).filter(Anuncio.perfil_id == perfil.id, Anuncio.estado == "activo")
                    .order_by(Anuncio.id.desc()).limit(3).all())
        productos = (db.query(Producto).filter(Producto.perfil_id == perfil.id)
                     .order_by(Producto.disponible.desc(), Producto.id.desc()).all())
        en_adopcion = (db.query(MascotaAdopcion).filter(MascotaAdopcion.refugio_id == perfil.id,
                                                        MascotaAdopcion.estado.in_(EN_ADOPCION))
                       .order_by(MascotaAdopcion.id.desc()).all())
    distancia = distancia_km(p.lat, p.lng, perfil.lat, perfil.lng) if p and not es_mio else None
    aviso_perdido = None
    if perfil.es_mascota:
        aviso_perdido = (db.query(ReportePerdido).filter(ReportePerdido.mascota_id == perfil.id,
                                                         ReportePerdido.tipo == "perdido",
                                                         ReportePerdido.estado == "activo")
                         .order_by(ReportePerdido.id.desc()).first())
    fotos_q = consulta_fotos(db, perfil.id)
    return render(request, db, "perfil.html", u, p, pf=perfil, posts=posts, seguidores=seguidores,
                  administra=bool(u and perfil.usuario_id == u.id),
                  n_duenos=db.query(func.count(DuenoMascota.id)).filter(DuenoMascota.perfil_id == perfil.id).scalar()
                  if es_mio else 0,
                  resenas=resenas.datos_perfil(db, perfil, u), recibe_citas=bool(citas.recibe_citas(db, perfil)),
                  fotos=fotos_q.limit(9).all(), n_fotos=fotos_q.count(),
                  siguiendo_n=siguiendo_n, lo_sigo=lo_sigo, es_mio=es_mio, cumple=cumple, faltan=faltan,
                  compatible=compatible, interes_enviado=interes_enviado, anuncios=anuncios, distancia=distancia,
                  aviso_perdido=aviso_perdido, mas_antiguo=posts[-1].id if len(posts) == 20 else None,
                  productos=productos, en_adopcion=en_adopcion)


@app.get("/mis-perfiles", response_class=HTMLResponse)
def mis_perfiles(request: Request):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    p = perfil_activo(u, db)
    return render(request, db, "mis_perfiles.html", u, p)


@app.post("/perfil/activar/{pid}")
def activar_perfil(request: Request, pid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    perfil = db.get(Perfil, pid)
    if not perfil or not u.es_dueno(perfil):
        raise HTTPException(404)
    if perfil.es_entidad:  # los negocios se usan en Pawibook Negocios
        request.session["negocio_id"] = perfil.id
        return RedirectResponse(portales.enlace_ir(request, "negocios", "/"), 303)
    u.perfil_activo_id = perfil.id
    db.commit()
    flash(request, f"Ahora estás usando Pawibook como {perfil.nombre}.")
    return RedirectResponse(volver(request), 303)


def ciudad_conocida(ciudad: str) -> Optional[str]:
    """Nombre bien escrito de una ciudad de catalogos.CIUDADES_PERU («chiclayo» -> «Chiclayo»), o None."""
    buscada = normalizar(ciudad or "")
    return next((nombre for nombre in cat.CIUDADES_PERU if normalizar(nombre) == buscada), None)


def centro_de_ciudad(ciudad: str):
    """Centro aproximado de una ciudad del Perú conocida, o None."""
    nombre = ciudad_conocida(ciudad)
    return list(cat.CIUDADES_PERU[nombre]) if nombre else None


def datos_vacios(tipo: str, categoria: str = None) -> dict:
    # Sin ciudad por defecto: Pawibook es para todo el Perú (antes venía «Lima» escrito)
    return {"tipo": tipo, "pais": "Perú", "ciudad": "", "mostrar_en_mapa": True, "tags": "",
            "especie": "perro", "categoria": categoria if categoria in cat.CATEGORIAS_ENTIDAD else "veterinaria"}


def datos_desde_form(form, tipo: str) -> dict:
    """Datos del formulario de perfil para volver a mostrarlo cuando hay un error."""
    datos = dict(form)
    datos.pop("foto", None)
    datos.pop("portada", None)
    datos["tipo"] = tipo
    if tipo == "entidad":
        datos["tags"] = ",".join(form.getlist("amenidades"))
    return datos


def perfil_a_datos(pf: Perfil) -> dict:
    campos = ["tipo", "nombre", "descripcion", "pais", "ciudad", "distrito", "lat", "lng", "mostrar_en_mapa",
              "especie", "raza", "sexo", "edad_aprox", "tags", "busca_pareja", "categoria", "direccion",
              "horario", "telefono", "email_contacto", "web", "foto", "portada", "oficial"]
    d = {c: getattr(pf, c) for c in campos}
    d["fecha_nacimiento"] = pf.fecha_nacimiento.isoformat() if pf.fecha_nacimiento else ""
    d["id"] = pf.id
    return d


@app.get("/perfil/nuevo", response_class=HTMLResponse)
def nuevo_perfil_form(request: Request, tipo: Optional[str] = None, bienvenida: int = 0, categoria: str = ""):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    p = perfil_activo(u, db)
    if tipo == "entidad":  # los negocios se crean en Pawibook Negocios
        ruta = "/perfil/nuevo" + (f"?categoria={quote(categoria)}" if categoria in cat.CATEGORIAS_ENTIDAD else "")
        return RedirectResponse(portales.enlace_ir(request, "negocios", ruta), 303)
    # Pawibook (familias) solo crea mascotas: los negocios se registran aparte, en Pawibook Negocios
    return render(request, db, "perfil_form.html", u, p, datos=datos_vacios("mascota"), nuevo=True,
                  bienvenida=bool(bienvenida))


@app.post("/perfil/nuevo")
async def crear_perfil(request: Request):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    form = await request.form()
    tipo = "mascota"  # en el portal de familias solo se crean mascotas
    pf = Perfil(usuario_id=u.id, tipo=tipo)
    error = await aplicar_formulario_perfil(db, pf, form, nuevo=True)
    if error:
        db.rollback()
        datos = datos_desde_form(form, tipo)
        return render(request, db, "perfil_form.html", u, perfil_activo(u, db), datos=datos, nuevo=True, error=error)
    repetido = apartar_envio(db, u, form)
    if repetido is not None:  # doble toque en «Crear perfil»: no se crea otro
        borrar_archivo(pf.foto)
        borrar_archivo(pf.portada)
        return RedirectResponse(repetido, 303)
    db.add(pf)
    db.flush()
    u.perfil_activo_id = pf.id
    marcar_envio(db, form, f"/p/{pf.handle}")
    db.commit()
    if pf.es_mascota and pf.busca_pareja:
        avisar_compatibles(db, pf)
    flash(request, f"¡{pf.nombre} ya está en Pawibook! 🐾")
    return RedirectResponse(f"/p/{pf.handle}", 303)


@app.get("/perfil/{pid}/editar", response_class=HTMLResponse)
def editar_perfil_form(request: Request, pid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    pf = db.get(Perfil, pid)
    if not pf or not u.es_dueno(pf):
        raise HTTPException(404)
    if pf.es_entidad:
        return RedirectResponse(portales.enlace_ir(request, "negocios", f"/perfil/{pf.id}/editar"), 303)
    return render(request, db, "perfil_form.html", u, perfil_activo(u, db), datos=perfil_a_datos(pf), nuevo=False,
                  puede_eliminar=pf.usuario_id == u.id)


@app.post("/perfil/{pid}/editar")
async def editar_perfil(request: Request, pid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    pf = db.get(Perfil, pid)
    if not pf or not u.es_dueno(pf) or not pf.es_mascota:
        raise HTTPException(404)
    form = await request.form()
    buscaba = bool(pf.busca_pareja)
    error = await aplicar_formulario_perfil(db, pf, form, nuevo=False)
    if error:
        db.rollback()
        datos = datos_desde_form(form, pf.tipo)
        datos.update({"id": pf.id, "foto": pf.foto, "portada": pf.portada})
        return render(request, db, "perfil_form.html", u, perfil_activo(u, db), datos=datos, nuevo=False, error=error)
    db.commit()
    if pf.es_mascota and pf.busca_pareja and not buscaba:
        avisar_compatibles(db, pf)
    flash(request, "Perfil actualizado.")
    return RedirectResponse(f"/p/{pf.handle}", 303)


async def aplicar_formulario_perfil(db: Session, pf: Perfil, form, nuevo: bool) -> Optional[str]:
    nombre = (form.get("nombre") or "").strip()[:120]
    if len(nombre) < 2:
        return "Escribe un nombre."
    descripcion = (form.get("descripcion") or "").strip()
    if contar_palabras(descripcion) > 500:
        return f"La descripción tiene {contar_palabras(descripcion)} palabras; el máximo es 500."
    pf.nombre = nombre
    pf.descripcion = descripcion
    pf.pais = (form.get("pais") or "Perú")[:80]
    pf.ciudad = (form.get("ciudad") or "").strip()[:120]
    pf.ciudad = ciudad_conocida(pf.ciudad) or pf.ciudad  # «chiclayo» -> «Chiclayo»
    pf.distrito = (form.get("distrito") or "").strip()[:120]
    lat, lng = a_float(form.get("lat")), a_float(form.get("lng"))
    if lat is not None and not (-90 <= lat <= 90) or lng is not None and not (-180 <= lng <= 180):
        lat = lng = None
    pf.mostrar_en_mapa = form.get("mostrar_en_mapa") == "1"

    if pf.tipo == "mascota":
        pf.lat, pf.lng = coordenada_aproximada(lat), coordenada_aproximada(lng)
        pf.especie = form.get("especie") if form.get("especie") in cat.ESPECIES else "otro"
        pf.raza = (form.get("raza") or "").strip()[:120]
        pf.sexo = form.get("sexo") if form.get("sexo") in cat.SEXOS else None
        fn = a_fecha(form.get("fecha_nacimiento"))
        if fn and fn > date.today():
            return "La fecha de cumpleaños no puede ser futura."
        pf.fecha_nacimiento = fn
        edad = a_int(form.get("edad_aprox"))
        pf.edad_aprox = edad if edad is not None and 0 <= edad <= 60 else None
        pf.tags = limpiar_tags(form.get("tags") or "")
        pf.busca_pareja = form.get("busca_pareja") == "1"
    else:
        pf.lat, pf.lng = lat, lng
        pf.categoria = form.get("categoria") if form.get("categoria") in cat.CATEGORIAS_ENTIDAD else "otro"
        pf.direccion = (form.get("direccion") or "").strip()[:250]
        pf.horario = (form.get("horario") or "").strip()[:250]
        pf.telefono = (form.get("telefono") or "").strip()[:60]
        pf.email_contacto = (form.get("email_contacto") or "").strip()[:200]
        pf.web = url_segura(form.get("web"))[:250]  # largo de la columna (PostgreSQL no lo corta solo)
        # En entidades, `tags` guarda lo que ofrece un restaurante pet friendly
        pf.tags = (",".join(a for a in form.getlist("amenidades") if a in cat.AMENIDADES_PET_FRIENDLY)
                   if pf.categoria == "restaurante" else "")

    try:
        foto = await guardar_imagen(form.get("foto"), "perfiles", 600, cuadrada=True)
        portada = await guardar_imagen(form.get("portada"), "portadas", 1600)
    except ValueError as e:
        return str(e)
    if foto:
        borrar_archivo(pf.foto)
        pf.foto = foto
    elif form.get("quitar_foto") == "1":
        borrar_archivo(pf.foto)
        pf.foto = None
    if portada:
        borrar_archivo(pf.portada)
        pf.portada = portada
    elif form.get("quitar_portada") == "1":
        borrar_archivo(pf.portada)
        pf.portada = None

    if nuevo or not pf.handle:
        pf.handle = handle_unico(db, nombre)
    return None


@app.post("/perfil/{pid}/imagen")
async def cambiar_imagen_perfil(request: Request, pid: int):
    """Cambio rápido desde el perfil: la foto de perfil o la portada, ya encuadradas en el navegador."""
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    pf = db.get(Perfil, pid)
    if not pf or not u.es_dueno(pf):
        raise HTTPException(404)
    form = await request.form()
    campo = form.get("campo")
    if campo not in ("foto", "portada"):
        await form.close()  # libera el archivo temporal de la subida
        raise HTTPException(400)
    try:
        ruta = await (guardar_imagen(form.get("imagen"), "perfiles", 600, cuadrada=True) if campo == "foto"
                      else guardar_imagen(form.get("imagen"), "portadas", 1600))
    except ValueError as e:
        flash(request, str(e), "error")
        return RedirectResponse(f"/p/{pf.handle}", 303)
    if not ruta:
        flash(request, "Elige una foto.", "error")
        return RedirectResponse(f"/p/{pf.handle}", 303)
    anterior = getattr(pf, campo)
    setattr(pf, campo, ruta)
    db.commit()
    borrar_archivo(anterior)
    flash(request, "Listo, cambiamos la foto de perfil." if campo == "foto" else "Listo, cambiamos la portada.")
    return RedirectResponse(f"/p/{pf.handle}", 303)


def borrar_perfil(db: Session, u: Usuario, pf: Perfil):
    """Elimina un perfil (mascota o negocio) con sus fotos, publicaciones y anuncios."""
    for post in pf.publicaciones:
        borrar_archivo(post.imagen)
    for anuncio in db.query(Anuncio).filter(Anuncio.perfil_id == pf.id):
        borrar_archivo(anuncio.imagen)
    # Catálogo y mascotas en adopción (sus filas y solicitudes las borra la base en cascada)
    for (imagen,) in db.query(Producto.imagen).filter(Producto.perfil_id == pf.id):
        borrar_archivo(imagen)
    for (foto,) in db.query(MascotaAdopcion.foto).filter(MascotaAdopcion.refugio_id == pf.id):
        borrar_archivo(foto)
    for (imagen,) in db.query(Historia.imagen).filter(Historia.perfil_id == pf.id):
        borrar_archivo(imagen)
    borrar_archivo(pf.foto)
    borrar_archivo(pf.portada)
    pid, tipo = pf.id, pf.tipo
    db.delete(pf)
    if u.perfil_activo_id == pid:
        u.perfil_activo_id = None
    db.commit()
    seguridad.registrar("perfil_eliminado", usuario=u.id, perfil=pid, tipo=tipo)


@app.post("/perfil/{pid}/eliminar")
async def eliminar_perfil(request: Request, pid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    pf = db.get(Perfil, pid)
    if not pf or pf.usuario_id != u.id or not pf.es_mascota:
        raise HTTPException(404)
    form = await request.form()
    if (form.get("confirmar") or "").strip().lower() != pf.nombre.strip().lower():
        flash(request, "Para eliminar escribe el nombre exacto del perfil.", "error")
        return RedirectResponse(f"/perfil/{pid}/editar", 303)
    nombre = pf.nombre
    borrar_perfil(db, u, pf)
    flash(request, f"Se eliminó el perfil de {nombre}.")
    return RedirectResponse("/mis-perfiles", 303)


# =================================================================== en memoria y Personal
# Cuando una mascota fallece, su dueño la pone "en memoria": el perfil pasa a su espacio Personal (solo él lo ve),
# se conservan sus fotos y publicaciones, y deja de salir en inicios, búsquedas, mapa y pareja, sin recordatorios.

def mascota_propia(u: Usuario, pid: int) -> Perfil:
    pf = next((x for x in u.perfiles if x.id == pid and x.es_mascota), None)  # solo quien la creó
    if not pf:
        raise HTTPException(404)
    return pf


@app.get("/perfil/{pid}/memoria", response_class=HTMLResponse)
def memoria_form(request: Request, pid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    pf = mascota_propia(u, pid)
    return render(request, db, "memoria_form.html", u, perfil_activo(u, db), pf=pf, error=None)


@app.post("/perfil/{pid}/memoria")
async def memoria_guardar(request: Request, pid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    pf = mascota_propia(u, pid)
    form = await request.form()
    fecha = a_fecha(form.get("fecha_partida"))
    if fecha and (fecha > date.today() or (pf.fecha_nacimiento and fecha < pf.fecha_nacimiento)):
        return render(request, db, "memoria_form.html", u, perfil_activo(u, db), pf=pf,
                      error="Revisa la fecha: no puede ser futura ni anterior a su nacimiento.")
    mensaje = form.get("mensaje")
    pf.en_memoria = True
    pf.fecha_partida = fecha
    pf.mensaje_memoria = " ".join(mensaje.split())[:300] or None if isinstance(mensaje, str) else None
    pf.busca_pareja = False
    if u.perfil_activo_id == pf.id:
        otra = next((x for x in u.mis_perfiles if x.presente and x.id != pf.id), None)
        u.perfil_activo_id = otra.id if otra else None
    db.commit()
    flash(request, f"🌈 {pf.nombre} está ahora en tu espacio Personal. Solo tú puedes ver su perfil y sus recuerdos. "
                   "¿Fue un error? Usa «Quitar de memoria».")
    return RedirectResponse("/personal", 303)


@app.post("/perfil/{pid}/memoria/quitar")
def memoria_quitar(request: Request, pid: int):
    """Por si se marcó por error: el perfil vuelve a ser visible como antes."""
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    pf = mascota_propia(u, pid)
    pf.en_memoria = False
    pf.fecha_partida = None
    pf.mensaje_memoria = None
    db.commit()
    flash(request, f"El perfil de {pf.nombre} vuelve a estar visible.")
    return RedirectResponse(f"/p/{pf.handle}", 303)


@app.get("/personal", response_class=HTMLResponse)
def personal(request: Request):
    """Espacio Personal: las mascotas en memoria de la cuenta, solo para su dueño."""
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    recuerdos = [x for x in u.mis_perfiles if x.es_mascota and x.en_memoria]
    fotos = {}
    if recuerdos:
        for post in (db.query(Publicacion).filter(Publicacion.perfil_id.in_([x.id for x in recuerdos]),
                                                  Publicacion.imagen.isnot(None))
                     .order_by(Publicacion.id.desc()).limit(200)):
            lista = fotos.setdefault(post.perfil_id, [])
            if len(lista) < 6:
                lista.append(post.imagen)
    return render(request, db, "personal.html", u, perfil_activo(u, db), recuerdos=recuerdos, fotos=fotos)


# =================================================================== seguir / amigos

@app.post("/api/seguir/{pid}")
def seguir(request: Request, pid: int):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    destino = db.get(Perfil, pid)
    if not destino or u.es_dueno(destino) or destino.en_memoria:
        raise HTTPException(400, "No puedes seguir este perfil.")
    s = db.query(Seguimiento).filter(Seguimiento.usuario_id == u.id, Seguimiento.perfil_id == pid).first()
    if s:
        db.delete(s)
        siguiendo = False
    else:
        db.add(Seguimiento(usuario_id=u.id, perfil_id=pid))
        siguiendo = True
        quien = nombre_familia(u)
        notificar(db, pid, "seguidor", f"{quien} empezó a seguir a {destino.nombre}." if destino.es_mascota
                  else f"{quien} empezó a seguirte.", f"/p/{p.handle}", actor_id=p.id, clave=f"sigue:u{u.id}:{pid}")
    try:
        db.commit()
    except IntegrityError:  # dos clics a la vez: ya quedó siguiendo
        db.rollback()
    total = db.query(func.count(Seguimiento.id)).filter(Seguimiento.perfil_id == pid).scalar()
    return {"siguiendo": siguiendo, "seguidores": total}


@app.get("/amigos", response_class=HTMLResponse)
def amigos(request: Request, tab: str = "amigos"):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    seguidos = (db.query(Perfil).join(Seguimiento, Seguimiento.perfil_id == Perfil.id)
                .filter(Seguimiento.usuario_id == u.id).order_by(Perfil.nombre).all())
    ids_sigo = {x.id for x in seguidos}
    # Familias (cuentas) que siguen a alguna de mis mascotas, con sus mascotas para seguirlas de vuelta
    mias = {x.id: x for x in u.mis_perfiles if x.es_mascota}
    familias = {}
    for s in (db.query(Seguimiento).options(selectinload(Seguimiento.usuario).selectinload(Usuario.perfiles))
              .filter(Seguimiento.perfil_id.in_(list(mias) or [0])).order_by(Seguimiento.creado.desc())):
        f = familias.setdefault(s.usuario_id, {"nombre": nombre_familia(s.usuario), "sigue_a": [],
                                               "mascotas": [x for x in s.usuario.perfiles if x.presente]})
        f["sigue_a"].append(mias[s.perfil_id].nombre)
    listas = {
        "amigos": [x for x in seguidos if x.presente],
        "entidades": [x for x in seguidos if x.es_entidad],
        "seguidores": list(familias.values()),
    }
    if tab not in listas:
        tab = "amigos"
    return render(request, db, "amigos.html", u, p, tab=tab, lista=listas[tab],
                  conteos={k: len(v) for k, v in listas.items()}, ids_sigo=ids_sigo)


# =================================================================== búsqueda

@app.get("/buscar", response_class=HTMLResponse)
def buscar(request: Request, q: str = "", tipo: str = "mascota", especie: str = "", raza: str = "", sexo: str = "",
           edad_min: str = "", edad_max: str = "", cerca: str = "", categoria: str = "", pais: str = ""):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    # Los perfiles propios también salen (p. ej. para ver cómo aparece tu negocio); sin botón de seguir.
    consulta = db.query(Perfil).options(selectinload(Perfil.usuario)).filter(Perfil.en_memoria.is_(False))
    if tipo in ("mascota", "entidad"):
        consulta = consulta.filter(Perfil.tipo == tipo)
    if tipo == "mascota":
        if especie in cat.ESPECIES:
            consulta = consulta.filter(Perfil.especie == especie)
        if sexo in cat.SEXOS:
            consulta = consulta.filter(Perfil.sexo == sexo)
    if tipo == "entidad" and categoria in cat.CATEGORIAS_ENTIDAD:
        consulta = consulta.filter(Perfil.categoria == categoria)
    if pais:
        consulta = consulta.filter(Perfil.pais == pais)
    candidatos = [] if tipo == "entidad" and categoria == "parque" else consulta.all()  # parques: solo del mapa
    for c in candidatos:
        c.es_lugar = False
    # Como en el mapa: también los lugares sin perfil (parques del admin y locales de OpenStreetMap, todos en Lima).
    # Van después de los negocios con perfil en Pawibook.
    if tipo in ("entidad", "todos") and (not pais or pais == "Perú") and (
            not categoria or categoria in cat.CATEGORIAS_BUSCAR):
        for l in db.query(Lugar).filter(Lugar.oculto.is_(False)).all():
            if categoria and cat.LUGAR_A_CATEGORIA.get(l.tipo, "otro") != categoria:
                continue
            l.es_lugar = True
            candidatos.append(l)

    terminos = normalizar(q).lstrip("#").split()
    raza_n = normalizar(raza)
    e_min, e_max = a_float(edad_min), a_float(edad_max)
    radio = a_float(cerca) if cerca not in ("", "distrito") else None
    resultados = []
    for c in candidatos:
        if terminos:
            if c.es_lugar:
                textos = [c.nombre, c.distrito, c.direccion, c.descripcion, cat.TIPOS_LUGAR.get(c.tipo, ("",))[0],
                          cat.CATEGORIAS_BUSCAR.get(cat.LUGAR_A_CATEGORIA.get(c.tipo, ""), ("",))[0]]
            else:
                textos = [c.nombre, c.handle, c.raza, c.tags, c.distrito, c.ciudad, c.descripcion, c.direccion,
                          cat.CATEGORIAS_ENTIDAD.get(c.categoria or "", ("",))[0],
                          cat.ESPECIES.get(c.especie or "", ("",))[0]]
            bolsa = normalizar(" ".join(filter(None, textos)))
            if not all(t in bolsa for t in terminos):
                continue
        if raza_n and (c.es_lugar or raza_n not in normalizar(c.raza)):
            continue
        if not c.es_lugar and c.es_mascota and (e_min is not None or e_max is not None):
            edad = edad_anios(c)
            if edad is None or (e_min is not None and edad < e_min) or (e_max is not None and edad > e_max + 0.999):
                continue
        c.distancia = distancia_km(p.lat, p.lng, c.lat, c.lng)
        if cerca == "distrito":
            if not p.distrito or normalizar(c.distrito) != normalizar(p.distrito):
                continue
        elif radio is not None:
            if c.distancia is None or c.distancia > radio:
                continue
        if c.es_lugar:
            c.tel = re.sub(r"[^\d+]", "", (c.telefono or "").split(";")[0])
            c.web_segura = url_segura(c.web) if c.web else ""
        resultados.append(c)
    # Primero los perfiles de Pawibook (verificados antes) y después los lugares del mapa
    if cerca or radio:
        resultados.sort(key=lambda c: (c.es_lugar, c.distancia is None, c.distancia or 0))
    else:
        def orden(c):  # perfiles: verificados primero y por nombre; lugares del mapa: del más cercano al más lejano
            if c.es_lugar:
                return (1, False, c.distancia is None, c.distancia or 0, normalizar(c.nombre))
            return (0, not c.verificada, False, 0, normalizar(c.nombre))
        resultados.sort(key=orden)
    filtros = {"q": q, "tipo": tipo, "especie": especie, "raza": raza, "sexo": sexo, "edad_min": edad_min,
               "edad_max": edad_max, "cerca": cerca, "categoria": categoria, "pais": pais}
    negocios_vistos = [c.id for c in resultados[:60] if not c.es_lugar and c.es_entidad]
    return render(request, db, "buscar.html", u, p, resultados=resultados[:60], total=len(resultados),
                  calif=resenas.resumen(db, negocios_vistos), con_citas=citas.ids_con_citas(db, negocios_vistos),
                  hay_lugares=any(c.es_lugar for c in resultados[:60]),
                  hay_osm=any(c.es_lugar and c.osm_id for c in resultados[:60]),
                  f=filtros, ids_sigo=ids_seguidos(db, u.id), sin_ubicacion=(p.lat is None),
                  hashtags=etiquetas.buscar_hashtags(db, q))


# =================================================================== pareja

def es_compatible(a: Perfil, b: Perfil) -> bool:
    if not (a and b and a.presente and b.presente):
        return False
    if a.usuario_id == b.usuario_id or not (a.busca_pareja and b.busca_pareja):
        return False
    if a.especie != b.especie or not a.sexo or not b.sexo or a.sexo == b.sexo:
        return False
    for m in (a, b):
        edad = edad_anios(m)
        if edad is not None and edad < 1:
            return False
    return True


def candidatos_pareja(db: Session, pet: Perfil):
    lista = db.query(Perfil).filter(Perfil.tipo == "mascota", Perfil.especie == pet.especie,
                                    Perfil.busca_pareja.is_(True), Perfil.en_memoria.is_(False),
                                    Perfil.usuario_id != pet.usuario_id).all()
    return [c for c in lista if es_compatible(pet, c)]


def avisar_compatibles(db: Session, pet: Perfil):
    for c in candidatos_pareja(db, pet):
        misma_raza = c.raza and pet.raza and normalizar(c.raza) == normalizar(pet.raza)
        notificar(db, c.id, "pareja",
                  f"💞 {pet.nombre} ({pet.raza or cat.ESPECIES.get(pet.especie, ('',))[0]}) también busca pareja"
                  + (" y es de tu misma raza." if misma_raza else "."),
                  "/pareja", actor_id=pet.id, clave=f"pareja-nueva:{pet.id}:{c.id}")
    db.commit()


@app.get("/pareja", response_class=HTMLResponse)
def pareja(request: Request, misma_raza: int = 0, cerca: str = ""):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    candidatos, recibidos, enviados_ids, matches = [], [], set(), set()
    edad = edad_anios(p) if p.es_mascota else None
    if p.es_mascota:
        enviados_ids = {i for (i,) in db.query(InteresPareja.para_id).filter(InteresPareja.de_id == p.id)}
        recibidos_ids = {i for (i,) in db.query(InteresPareja.de_id).filter(InteresPareja.para_id == p.id)}
        matches = enviados_ids & recibidos_ids
        ocultos = ids_en_memoria(db)
        if recibidos_ids - ocultos:
            recibidos = db.query(Perfil).filter(Perfil.id.in_(recibidos_ids - ocultos)).all()
    if p.es_mascota and p.busca_pareja:
        candidatos = candidatos_pareja(db, p)
        for c in candidatos:
            c.distancia = distancia_km(p.lat, p.lng, c.lat, c.lng)
            c.misma_raza = bool(c.raza and p.raza and normalizar(c.raza) == normalizar(p.raza))
        if misma_raza:
            candidatos = [c for c in candidatos if c.misma_raza]
        radio = a_float(cerca)
        if radio:
            candidatos = [c for c in candidatos if c.distancia is not None and c.distancia <= radio]
        candidatos.sort(key=lambda c: (not c.misma_raza, c.distancia is None, c.distancia or 0))
    return render(request, db, "pareja.html", u, p, candidatos=candidatos, recibidos=recibidos,
                  enviados_ids=enviados_ids, matches=matches, misma_raza=misma_raza, cerca=cerca, edad=edad)


@app.post("/pareja/estado")
async def pareja_estado(request: Request):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    if not p.es_mascota:
        raise HTTPException(400)
    form = await request.form()
    activar = form.get("activar") == "1"
    if activar and not p.sexo:
        flash(request, "Indica el sexo de tu mascota en su perfil para activar la búsqueda de pareja.", "error")
        return RedirectResponse(f"/perfil/{p.id}/editar", 303)
    p.busca_pareja = activar
    db.commit()
    if activar:
        avisar_compatibles(db, p)
        flash(request, f"Búsqueda de pareja activada para {p.nombre}. Te avisaremos cuando haya mascotas compatibles.")
    else:
        flash(request, "Búsqueda de pareja desactivada.")
    return RedirectResponse("/pareja", 303)


@app.post("/api/pareja/interes/{pid}")
def pareja_interes(request: Request, pid: int):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    otro = db.get(Perfil, pid)
    if not otro or not es_compatible(p, otro):
        raise HTTPException(400, "Estas mascotas no son compatibles o alguna desactivó la búsqueda.")
    if not db.query(InteresPareja.id).filter(InteresPareja.de_id == p.id, InteresPareja.para_id == pid).first():
        db.add(InteresPareja(de_id=p.id, para_id=pid))
        notificar(db, pid, "pareja", f"💞 A {p.nombre} le interesa conocer a {otro.nombre}.", f"/p/{p.handle}",
                  actor_id=p.id, clave=f"interes:{p.id}:{pid}")
    mutuo = db.query(InteresPareja.id).filter(InteresPareja.de_id == pid, InteresPareja.para_id == p.id).first()
    if mutuo:
        # Con match ya no "buscan pareja": dejan de salir como candidatas (se puede volver a activar en Pareja)
        p.busca_pareja = otro.busca_pareja = False
        nota = " Ya no aparecerán como “busca pareja”; pueden volver a activarlo en Pareja."
        notificar(db, pid, "match", f"🎉 ¡Match! {p.nombre} y {otro.nombre} se interesaron mutuamente." + nota,
                  f"/p/{p.handle}", actor_id=p.id, clave=f"match:{p.id}:{pid}:a")
        notificar(db, p.id, "match", f"🎉 ¡Match! {otro.nombre} y {p.nombre} se interesaron mutuamente." + nota,
                  f"/p/{otro.handle}", actor_id=otro.id, clave=f"match:{p.id}:{pid}:b")
    db.commit()
    return {"estado": "match" if mutuo else "enviado"}


# =================================================================== adopciones
# Los refugios publican sus mascotas desde Pawibook Negocios (negocios.py); aquí las familias las ven y postulan.

EN_ADOPCION = ("disponible", "reservado")
LIMITE_SOLICITUDES_HORA = 10


def consulta_adopciones(db: Session):
    return db.query(MascotaAdopcion).options(selectinload(MascotaAdopcion.refugio))


def mascota_para_avisos(u: Usuario) -> Optional[int]:
    """Perfil (mascota) donde dejar las notificaciones de una cuenta, o None si no tiene mascotas."""
    mascotas = [x for x in u.mis_perfiles if x.presente]
    elegida = next((x for x in mascotas if x.id == u.perfil_activo_id), None) or (mascotas[0] if mascotas else None)
    return elegida.id if elegida else None


@app.get("/adopciones", response_class=HTMLResponse)
def adopciones(request: Request, tab: str = "disponibles", especie: str = "", sexo: str = "", tamano: str = "",
               distrito: str = "", cerca: str = ""):
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    p = perfil_activo(u, db) if u else None
    if tab not in ("disponibles", "adoptados", "solicitudes") or (tab == "solicitudes" and not u):
        tab = "disponibles"
    conteos = {
        "disponibles": db.query(func.count(MascotaAdopcion.id)).filter(MascotaAdopcion.estado.in_(EN_ADOPCION)).scalar(),
        "adoptados": db.query(func.count(MascotaAdopcion.id)).filter(MascotaAdopcion.estado == "adoptado").scalar(),
    }
    solicitudes = []
    if u:
        solicitudes = (db.query(SolicitudAdopcion)
                       .options(selectinload(SolicitudAdopcion.adopcion).selectinload(MascotaAdopcion.refugio))
                       .filter(SolicitudAdopcion.usuario_id == u.id).order_by(SolicitudAdopcion.id.desc()).all())
        conteos["solicitudes"] = len(solicitudes)
    lista = []
    if tab != "solicitudes":
        q = consulta_adopciones(db)
        if tab == "adoptados":
            q = q.filter(MascotaAdopcion.estado == "adoptado").order_by(MascotaAdopcion.adoptado_en.desc(),
                                                                       MascotaAdopcion.id.desc())
        else:
            q = q.filter(MascotaAdopcion.estado.in_(EN_ADOPCION)).order_by(MascotaAdopcion.id.desc())
        if especie in cat.ESPECIES:
            q = q.filter(MascotaAdopcion.especie == especie)
        if sexo in cat.SEXOS:
            q = q.filter(MascotaAdopcion.sexo == sexo)
        if tamano in cat.TAMANOS:
            q = q.filter(MascotaAdopcion.tamano == tamano)
        lista = q.limit(300).all()
        if distrito:
            lista = [a for a in lista if normalizar(distrito) in normalizar(a.refugio.distrito)]
        for a in lista:
            a.distancia = distancia_km(p.lat, p.lng, a.refugio.lat, a.refugio.lng) if p else None
        radio = a_float(cerca)
        if p and cerca == "distrito":
            lista = [a for a in lista if p.distrito and normalizar(a.refugio.distrito) == normalizar(p.distrito)]
        elif p and radio:
            lista = [a for a in lista if a.distancia is not None and a.distancia <= radio]
        if tab == "disponibles":  # primero las disponibles; con ubicación, las más cercanas
            lista.sort(key=lambda a: (not a.disponible, a.distancia is None, a.distancia or 0))
    refugios = (db.query(Perfil).filter(Perfil.tipo == "entidad", Perfil.categoria.in_(cat.ENTIDADES_ADOPCION))
                .order_by(Perfil.verificada.desc(), Perfil.nombre).limit(12).all())
    return render(request, db, "adopciones.html", u, p, lista=lista[:60], total=len(lista), tab=tab, conteos=conteos,
                  solicitudes=solicitudes, refugios=refugios,
                  f={"especie": especie, "sexo": sexo, "tamano": tamano, "distrito": distrito, "cerca": cerca})


def pagina_adopcion(request: Request, db: Session, a: MascotaAdopcion, u, error: str = None, datos: dict = None,
                    codigo: int = 200):
    p = perfil_activo(u, db) if u else None
    es_mio = bool(u and a.refugio.usuario_id == u.id)
    solicitud = None
    if u:
        solicitud = db.query(SolicitudAdopcion).filter(SolicitudAdopcion.adopcion_id == a.id,
                                                       SolicitudAdopcion.usuario_id == u.id).first()
    if datos is None:
        anterior = (db.query(SolicitudAdopcion.telefono).filter(SolicitudAdopcion.usuario_id == u.id)
                    .order_by(SolicitudAdopcion.id.desc()).first()) if u else None
        datos = {"telefono": anterior[0] if anterior else "", "mensaje": ""}
    otras = (consulta_adopciones(db).filter(MascotaAdopcion.refugio_id == a.refugio_id, MascotaAdopcion.id != a.id,
                                            MascotaAdopcion.estado.in_(EN_ADOPCION))
             .order_by(MascotaAdopcion.id.desc()).limit(6).all())
    respuesta = render(request, db, "adopcion.html", u, p, a=a, es_mio=es_mio, solicitud=solicitud, otras=otras,
                       error=error, datos=datos, enlace=f"{str(request.base_url).rstrip('/')}/adopciones/{a.id}",
                       distancia=distancia_km(p.lat, p.lng, a.refugio.lat, a.refugio.lng) if p and not es_mio else None)
    respuesta.status_code = codigo
    return respuesta


@app.get("/adopciones/{aid}", response_class=HTMLResponse)
def ver_adopcion(request: Request, aid: int):
    db = obtener_db(request)
    a = consulta_adopciones(db).filter(MascotaAdopcion.id == aid).first()
    if not a:
        raise HTTPException(404)
    return pagina_adopcion(request, db, a, usuario_sesion(request, db))


@app.post("/adopciones/{aid}/solicitar")
async def solicitar_adopcion(request: Request, aid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    a = consulta_adopciones(db).filter(MascotaAdopcion.id == aid).first()
    if not a:
        raise HTTPException(404)
    form = await request.form()
    datos = {"telefono": (form.get("telefono") or "").strip()[:60], "mensaje": (form.get("mensaje") or "").strip()}
    if a.refugio.usuario_id == u.id:
        return pagina_adopcion(request, db, a, u, "Es una mascota de tu propio refugio.", datos, 400)
    if not a.disponible:
        return pagina_adopcion(request, db, a, u, f"{a.nombre} ya no está recibiendo solicitudes.", datos, 400)
    if db.query(SolicitudAdopcion.id).filter(SolicitudAdopcion.adopcion_id == a.id,
                                             SolicitudAdopcion.usuario_id == u.id).first():
        flash(request, f"Ya enviaste tu solicitud para {a.nombre}.")
        return RedirectResponse(f"/adopciones/{a.id}", 303)
    if len(re.sub(r"\D", "", datos["telefono"])) < 6:
        return pagina_adopcion(request, db, a, u, "Deja un teléfono o WhatsApp para que el refugio pueda contactarte.",
                               datos, 400)
    if len(datos["mensaje"]) < 20:
        return pagina_adopcion(request, db, a, u, "Cuéntale al refugio un poco sobre ti y tu hogar (al menos 20 "
                                                  "caracteres).", datos, 400)
    if intentos_agotados(request, ("adopcion", f"u{u.id}", LIMITE_SOLICITUDES_HORA, 3600)):
        return pagina_adopcion(request, db, a, u, "Enviaste muchas solicitudes en poco tiempo. Inténtalo más tarde.",
                               datos, 429)
    s = SolicitudAdopcion(adopcion_id=a.id, usuario_id=u.id, telefono=datos["telefono"],
                          mensaje=datos["mensaje"][:1500])
    db.add(s)
    db.flush()
    notificar(db, a.refugio_id, "adopcion", f"🏡 {u.nombre} quiere adoptar a {a.nombre}.",
              f"{portales.PREFIJO}/adopciones#solicitud-{s.id}", clave=f"solicitud:{s.id}")
    db.commit()
    correos.enviar_en_segundo_plano(a.refugio.usuario.email, *correos.correo_solicitud_adopcion(
        a.refugio.nombre, a.nombre, u.nombre, f"{url_publica_negocios()}/adopciones"))
    flash(request, f"¡Solicitud enviada! {a.refugio.nombre} revisará tu mensaje y te contactará. "
                   "Puedes ver su estado en «Mis solicitudes».")
    return RedirectResponse(f"/adopciones/{a.id}", 303)


@app.post("/adopciones/solicitud/{sid}/retirar")
def retirar_solicitud(request: Request, sid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    s = db.get(SolicitudAdopcion, sid)
    if not s or s.usuario_id != u.id:
        raise HTTPException(404)
    nombre = s.adopcion.nombre
    db.query(Notificacion).filter(Notificacion.clave == f"solicitud:{s.id}").delete(synchronize_session=False)
    db.delete(s)
    db.commit()
    flash(request, f"Retiraste tu solicitud para adoptar a {nombre}.")
    return RedirectResponse("/adopciones?tab=solicitudes", 303)


# =================================================================== calendario

@app.get("/calendario", response_class=HTMLResponse)
def calendario(request: Request, mes: str = "", mascota: str = ""):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    mascota = a_int(mascota)
    hoy = date.today()
    try:
        anio, m = (int(x) for x in mes.split("-"))
        primero = date(anio, m, 1)
    except Exception:
        primero = hoy.replace(day=1)
    siguiente = (primero.replace(day=28) + timedelta(days=4)).replace(day=1)
    anterior = (primero - timedelta(days=1)).replace(day=1)

    mascotas = mis_mascotas(u)
    ids = [x.id for x in mascotas if (mascota is None or x.id == mascota)]
    inicio_grilla = primero - timedelta(days=primero.weekday())
    fin_grilla = inicio_grilla + timedelta(days=41)

    por_dia = {}
    if ids:
        for e in (db.query(Evento).options(selectinload(Evento.mascota))
                  .filter(Evento.perfil_id.in_(ids), Evento.fecha >= inicio_grilla, Evento.fecha <= fin_grilla)
                  .order_by(Evento.hora).all()):
            por_dia.setdefault(e.fecha, []).append({"evento": e, "tipo": e.tipo, "titulo": e.titulo,
                                                    "mascota": e.mascota, "hora": e.hora})
        amigos = (db.query(Perfil).join(Seguimiento, Seguimiento.perfil_id == Perfil.id)
                  .filter(Seguimiento.usuario_id == u.id, Perfil.tipo == "mascota", Perfil.en_memoria.is_(False),
                          Perfil.fecha_nacimiento.isnot(None)).all())
        cumpleaneros = [x for x in mascotas if x.id in ids] + amigos
        dia = inicio_grilla
        while dia <= fin_grilla:
            for c in cumpleaneros:
                if c.fecha_nacimiento and cumple_en_fecha(c.fecha_nacimiento, dia) and dia >= c.fecha_nacimiento:
                    anios = dia.year - c.fecha_nacimiento.year
                    propio = u.es_dueno(c)
                    por_dia.setdefault(dia, []).insert(0, {
                        "evento": None, "tipo": "cumpleanos", "mascota": c, "hora": None,
                        "titulo": f"{c.nombre} cumple {anios}" if propio else f"Cumple {c.nombre} (amigo)"})
            dia += timedelta(days=1)

    semanas, dia = [], inicio_grilla
    for _ in range(6):
        semana = []
        for _ in range(7):
            semana.append({"fecha": dia, "del_mes": dia.month == primero.month, "hoy": dia == hoy,
                           "items": por_dia.get(dia, [])})
            dia += timedelta(days=1)
        semanas.append(semana)
    if all(not d["del_mes"] for d in semanas[-1]):
        semanas.pop()

    proximos = proximos_eventos(db, u, hoy, dias=60, limite=8)
    if mascota:
        proximos = [x for x in proximos if x["mascota"].id == mascota or not u.es_dueno(x["mascota"])]
    return render(request, db, "calendario.html", u, p, semanas=semanas, primero=primero, anterior=anterior,
                  siguiente=siguiente, mascotas=mascotas, filtro_mascota=mascota, proximos=proximos)


@app.post("/calendario/evento")
async def guardar_evento(request: Request):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    form = await request.form()
    mascota = db.get(Perfil, a_int(form.get("mascota_id")))
    if not mascota or not u.es_dueno(mascota) or not mascota.es_mascota:
        flash(request, "Elige una de tus mascotas.", "error")
        return RedirectResponse("/calendario", 303)
    fecha = a_fecha(form.get("fecha"))
    titulo = (form.get("titulo") or "").strip()[:200]
    if not fecha or not titulo:
        flash(request, "El evento necesita título y fecha.", "error")
        return RedirectResponse("/calendario", 303)
    eid = a_int(form.get("evento_id"))
    if eid:
        ev = db.get(Evento, eid)
        if not ev or ev.perfil_id not in {x.id for x in u.mis_perfiles}:
            raise HTTPException(404)
    else:
        ev = Evento()
        db.add(ev)
    alerta = a_int(form.get("alerta_dias"))
    nueva_alerta = alerta if alerta in (0, 1, 3, 7) else None
    if eid and (ev.fecha != fecha or ev.alerta_dias != nueva_alerta):
        ev.alerta_enviada = False
    ev.perfil_id = mascota.id
    ev.tipo = form.get("tipo") if form.get("tipo") in cat.TIPOS_EVENTO else "otro"
    ev.titulo = titulo
    ev.fecha = fecha
    hora = (form.get("hora") or "").strip()
    ev.hora = hora[:5] if len(hora) >= 4 else None
    ev.lugar = (form.get("lugar") or "").strip()[:200] or None
    ev.notas = (form.get("notas") or "").strip()[:1000] or None
    ev.alerta_dias = nueva_alerta
    db.commit()
    request.session["ult_recordatorio"] = 0
    flash(request, "Evento guardado en el calendario." if not eid else "Evento actualizado.")
    return RedirectResponse(f"/calendario?mes={fecha:%Y-%m}", 303)


@app.post("/calendario/evento/{eid}/eliminar")
def eliminar_evento(request: Request, eid: int):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    ev = db.get(Evento, eid)
    if not ev or ev.perfil_id not in {x.id for x in u.mis_perfiles}:
        raise HTTPException(404)
    mes = f"{ev.fecha:%Y-%m}"
    db.delete(ev)
    db.commit()
    flash(request, "Evento eliminado.")
    return RedirectResponse(f"/calendario?mes={mes}", 303)


@app.get("/calendario/evento/{eid}.ics")
def evento_ics(request: Request, eid: int):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    ev = db.get(Evento, eid)
    if not ev or ev.perfil_id not in {x.id for x in u.mis_perfiles}:
        raise HTTPException(404)

    def esc(t):
        return (t or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    if ev.hora:
        inicio = datetime.combine(ev.fecha, datetime.strptime(ev.hora, "%H:%M").time())
        dt = f"DTSTART:{inicio:%Y%m%dT%H%M%S}\r\nDTEND:{inicio + timedelta(hours=1):%Y%m%dT%H%M%S}"
    else:
        dt = f"DTSTART;VALUE=DATE:{ev.fecha:%Y%m%d}\r\nDTEND;VALUE=DATE:{ev.fecha + timedelta(days=1):%Y%m%d}"
    alarma = ""
    if ev.alerta_dias is not None:
        alarma = (f"BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:{esc(ev.titulo)}\r\n"
                  f"TRIGGER:-P{max(ev.alerta_dias, 0)}DT{0 if ev.alerta_dias else 2}H\r\nEND:VALARM\r\n")
    ics = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Pawibook//ES\r\nBEGIN:VEVENT\r\n"
        f"UID:pawibook-evento-{ev.id}@pawibook.com\r\nDTSTAMP:{datetime.utcnow():%Y%m%dT%H%M%SZ}\r\n{dt}\r\n"
        f"SUMMARY:{esc(ev.titulo)} ({esc(ev.mascota.nombre)})\r\n"
        + (f"LOCATION:{esc(ev.lugar)}\r\n" if ev.lugar else "")
        + (f"DESCRIPTION:{esc(ev.notas)}\r\n" if ev.notas else "")
        + alarma + "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    return Response(ics, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pawibook-evento-{ev.id}.ics"'})


# =================================================================== mapa

@app.get("/mapa", response_class=HTMLResponse)
def mapa(request: Request):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    return render(request, db, "mapa.html", u, p)


@app.get("/api/mapa")
def api_mapa(request: Request):
    db = obtener_db(request)
    u, p = requiere_api(request, db)
    marcadores = []
    en_adopcion = dict(db.query(MascotaAdopcion.refugio_id, func.count(MascotaAdopcion.id))
                       .filter(MascotaAdopcion.estado == "disponible").group_by(MascotaAdopcion.refugio_id).all())
    entidades = db.query(Perfil).filter(Perfil.tipo == "entidad", Perfil.lat.isnot(None), Perfil.lng.isnot(None),
                                        Perfil.mostrar_en_mapa.is_(True)).all()
    calif = resenas.resumen(db, [e.id for e in entidades])
    con_citas = citas.ids_con_citas(db, [e.id for e in entidades])
    for e in entidades:
        nombre_cat, emoji = cat.CATEGORIAS_ENTIDAD.get(e.categoria or "otro", ("Otro", "⭐"))
        n_adopcion = en_adopcion.get(e.id, 0)
        marcadores.append({
            "capa": cat.CATEGORIA_A_CAPA.get(e.categoria or "otro", "servicios"), "nombre": e.nombre,
            "sub": nombre_cat + (f" · 🐾 {n_adopcion} en adopción" if n_adopcion else "")
                   + (" · " + e.direccion if e.direccion else ""), "horario": e.horario or "",
            "lat": e.lat, "lng": e.lng, "url": f"/p/{e.handle}", "emoji": emoji, "verificada": bool(e.verificada),
            "distrito": e.distrito or "", "perfil": True, "foto": e.foto,  # tiene perfil en Pawibook: resalta
            "calificacion": calif.get(e.id), "citas": e.id in con_citas,
        })
    for l in db.query(Lugar).filter(Lugar.oculto.is_(False)).all():
        etiqueta, emoji, capa = cat.TIPOS_LUGAR.get(l.tipo, ("Otro", "📍", "servicios"))
        marcadores.append({"capa": capa, "nombre": l.nombre,
                           "sub": " · ".join(x for x in (etiqueta, l.direccion, l.distrito) if x),
                           # sin el enlace a la fuente (restaurantes pet friendly según medios): en el globo no cabe
                           "horario": l.horario or re.sub(r":?\s*https?://\S+", "", l.descripcion or "").strip(),
                           "telefono": l.telefono or "",
                           "web": url_segura(l.web) or "", "osm": bool(l.osm_id),
                           "lat": l.lat, "lng": l.lng, "url": None, "emoji": emoji})
    seguidos = ids_seguidos(db, u.id)
    mios = {x.id for x in u.mis_perfiles}
    mascotas = db.query(Perfil).filter(Perfil.tipo == "mascota", Perfil.lat.isnot(None), Perfil.lng.isnot(None),
                                       Perfil.mostrar_en_mapa.is_(True), Perfil.en_memoria.is_(False)).all()
    for m in mascotas:
        mismo_distrito = p.distrito and m.distrito and normalizar(m.distrito) == normalizar(p.distrito)
        if m.id in mios or not (m.id in seguidos or mismo_distrito):
            continue
        desfase = ((m.id * 37) % 100 - 50) / 25000  # separa marcadores que caen en el mismo punto
        marcadores.append({
            "capa": "amigos", "nombre": m.nombre,
            "sub": f"{m.raza or cat.ESPECIES.get(m.especie or 'otro', ('',))[0]} · {m.distrito or ''}"
                   + (" · Amigo" if m.id in seguidos else " · Vecino"),
            "horario": "", "lat": m.lat + desfase, "lng": m.lng - desfase, "url": f"/p/{m.handle}",
            "emoji": emoji_perfil(m), "foto": m.foto,
        })
    desde = datetime.now() - timedelta(days=60)
    for r in (db.query(ReportePerdido).options(selectinload(ReportePerdido.mascota))
              .filter(ReportePerdido.estado == "activo", ReportePerdido.lat.isnot(None),
                      ReportePerdido.lng.isnot(None), ReportePerdido.creado >= desde).all()):
        sello = cat.TIPOS_AVISO.get(r.tipo, ("", "📍", ""))
        marcadores.append({
            "capa": "perdidos", "nombre": titulo_aviso(r),
            "sub": " · ".join(x for x in [sello[2], r.distrito, fecha_corta(r.fecha)] if x),
            "horario": r.referencia or "", "lat": r.lat, "lng": r.lng, "url": f"/perdidos/{r.id}",
            "emoji": sello[1], "foto": r.foto_mostrar, "boton": "Ver aviso", "sin_ruta": True,
        })
    centro = [p.lat, p.lng] if p.lat is not None else (centro_de_ciudad(p.ciudad) or list(cat.CENTRO_MAPA))
    return {"centro": centro, "marcadores": marcadores, "capas": cat.CAPAS_MAPA,
            "registrar_negocio": portales.enlace_ir(request, "negocios", "/")}


# =================================================================== anuncios

@app.get("/anuncios")
def anuncios_en_negocios(request: Request):
    """Los anuncios se crean y gestionan en Pawibook Negocios."""
    return RedirectResponse(portales.enlace_ir(request, "negocios", "/anuncios"), 303)


@app.get("/anuncio/{aid}/ir")
def ir_anuncio(request: Request, aid: int):
    db = obtener_db(request)
    a = db.get(Anuncio, aid)
    if not a:
        raise HTTPException(404)
    hoy = date.today()
    vigente = (a.estado == "activo" and (a.fecha_inicio is None or a.fecha_inicio <= hoy)
               and (a.fecha_fin is None or a.fecha_fin >= hoy))
    if not vigente:
        # Un anuncio sin aprobar no debe servir para mandar gente a un enlace que nadie revisó.
        return RedirectResponse(f"/p/{a.anunciante.handle}", 303)
    a.clics = (a.clics or 0) + 1
    db.commit()
    return RedirectResponse(a.enlace or f"/p/{a.anunciante.handle}", 303)


# =================================================================== restaurantes pet friendly

@app.get("/pet-friendly", response_class=HTMLResponse)
def pet_friendly(request: Request, q: str = "", distrito: str = "", amenidad: List[str] = Query(default=[])):
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    p = perfil_activo(u, db) if u else None
    filtros_amen = [a for a in amenidad if a in cat.AMENIDADES_PET_FRIENDLY]
    items = []
    for e in db.query(Perfil).filter(Perfil.tipo == "entidad", Perfil.categoria == "restaurante").all():
        items.append({"perfil": e, "nombre": e.nombre, "distrito": e.distrito, "direccion": e.direccion,
                      "horario": e.horario, "descripcion": e.descripcion, "lat": e.lat, "lng": e.lng,
                      "verificada": bool(e.verificada),
                      "amenidades": [a for a in e.lista_tags if a in cat.AMENIDADES_PET_FRIENDLY]})
    for l in db.query(Lugar).filter(Lugar.tipo == "restaurante", Lugar.oculto.is_(False)).all():
        items.append({"perfil": None, "nombre": l.nombre, "distrito": l.distrito, "direccion": l.direccion,
                      "horario": "", "descripcion": l.descripcion, "lat": l.lat, "lng": l.lng,
                      "verificada": False, "amenidades": []})
    distritos = sorted({x["distrito"] for x in items if x["distrito"]}, key=normalizar)

    terminos = normalizar(q).split()
    resultados = []
    for x in items:
        if terminos:
            bolsa = normalizar(" ".join(filter(None, [x["nombre"], x["distrito"], x["direccion"], x["descripcion"]])))
            if not all(t in bolsa for t in terminos):
                continue
        if distrito and normalizar(x["distrito"]) != normalizar(distrito):
            continue
        if any(a not in x["amenidades"] for a in filtros_amen):
            continue
        x["distancia"] = distancia_km(p.lat, p.lng, x["lat"], x["lng"]) if p else None
        resultados.append(x)
    if any(x["distancia"] is not None for x in resultados):
        resultados.sort(key=lambda x: (x["distancia"] is None, x["distancia"] or 0))
    else:
        resultados.sort(key=lambda x: (not x["verificada"], normalizar(x["nombre"])))
    return render(request, db, "pet_friendly.html", u, p, resultados=resultados, distritos=distritos,
                  f={"q": q, "distrito": distrito, "amenidad": filtros_amen},
                  ids_sigo=ids_seguidos(db, u.id) if u else set())


# =================================================================== trivia de mascotas
# Pública (se puede compartir sin cuenta). Las preguntas están en trivia.py; el juego corre en el navegador.

@app.get("/trivia", response_class=HTMLResponse)
@app.get("/trivia/{tema}", response_class=HTMLResponse)
def trivia_pagina(request: Request, tema: str = ""):
    if tema and tema not in trivia.TEMAS:
        raise HTTPException(404)
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    p = perfil_activo(u, db) if u else None
    return render(request, db, "trivia.html", u, p, temas=trivia.temas(), tema=tema,
                  info_tema=trivia.TEMAS.get(tema), preguntas=trivia.preguntas(tema) if tema else [],
                  por_ronda=trivia.PREGUNTAS_POR_RONDA, sugerido=trivia.tema_de(p.especie) if p else None)


@app.post("/trivia/compartir")
async def trivia_compartir(request: Request):
    """Publica el resultado de una ronda en el inicio, como la mascota activa. El texto lo arma el servidor."""
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    form = await request.form()
    tema = str(form.get("tema") or "")
    try:
        aciertos = int(form.get("aciertos"))
    except (TypeError, ValueError):
        aciertos = -1
    total = trivia.PREGUNTAS_POR_RONDA
    if tema not in trivia.TEMAS or not 0 <= aciertos <= total:
        raise HTTPException(400, "Resultado no válido.")
    if intentos_agotados(request, ("trivia-compartir", str(u.id), 10, 3600)):
        flash(request, "Ya compartiste varios resultados. Inténtalo más tarde.", "error")
        return RedirectResponse(f"/trivia/{tema}", 303)
    enlace = f"{url_publica()}/trivia/{tema}"
    post = Publicacion(perfil_id=p.id, texto=trivia.texto_compartir(tema, aciertos, total, enlace))
    db.add(post)
    db.flush()
    etiquetas.indexar(db, post)
    db.commit()
    flash(request, f"¡Listo! Compartiste tu resultado como {p.nombre}.")
    return RedirectResponse("/", 303)


# =================================================================== mascotas perdidas y encontradas

FEMENINO_ESPECIE = {"perro": "perrita", "gato": "gata", "conejo": "coneja"}


def sustantivo_especie(especie: str, sexo: str):
    """Sustantivo y género para redactar avisos con la concordancia correcta: ('perrita', 'f'), ('gato', 'm')."""
    e = especie if especie in cat.ESPECIES else "otro"
    if e == "otro":
        return "mascota", "f"
    if sexo == "hembra" and e in FEMENINO_ESPECIE:
        return FEMENINO_ESPECIE[e], "f"
    return cat.ESPECIES[e][0].lower(), ("f" if e in ("ave", "tortuga") else "m")


def titulo_aviso(r: ReportePerdido) -> str:
    sust, g = sustantivo_especie(r.especie, r.sexo)
    o = "a" if g == "f" else "o"
    if r.es_perdido:
        return f"Se busca a {r.nombre}" if r.activo else f"¡{r.nombre} volvió a casa!"
    if r.activo:
        return f"{sust.capitalize()} encontrad{o}" + (f" en {r.distrito}" if r.distrito else "")
    return f"{sust.capitalize()} reunid{o} con su familia"


templates.env.globals["titulo_aviso"] = titulo_aviso


def es_cercano(lat1, lng1, distrito1, lat2, lng2, distrito2, radio_km: float) -> bool:
    d = distancia_km(lat1, lng1, lat2, lng2)
    if d is not None and d <= radio_km:
        return True
    return bool(distrito1 and distrito2 and normalizar(distrito1) == normalizar(distrito2))


def consulta_avisos(db: Session):
    return db.query(ReportePerdido).options(selectinload(ReportePerdido.mascota), selectinload(ReportePerdido.autor))


def avisos_cercanos(db: Session, p: Perfil, limite: int = 3):
    desde = datetime.now() - timedelta(days=45)
    lista = (consulta_avisos(db).filter(ReportePerdido.estado == "activo", ReportePerdido.creado >= desde)
             .order_by(ReportePerdido.id.desc()).limit(200).all())
    return [r for r in lista if es_cercano(p.lat, p.lng, p.distrito, r.lat, r.lng, r.distrito,
                                           cat.RADIO_COINCIDENCIA_KM)][:limite]


def coincidencias(db: Session, r: ReportePerdido, limite: int = 6):
    """Avisos del tipo contrario (perdido <-> encontrado) que podrían ser la misma mascota."""
    opuesto = "encontrado" if r.es_perdido else "perdido"
    q = consulta_avisos(db).filter(ReportePerdido.tipo == opuesto, ReportePerdido.estado == "activo",
                                   ReportePerdido.id != r.id, ReportePerdido.usuario_id != r.usuario_id,
                                   ReportePerdido.creado >= datetime.now() - timedelta(days=90))
    if r.especie and r.especie != "otro":
        q = q.filter(ReportePerdido.especie == r.especie)
    lista = [x for x in q.order_by(ReportePerdido.id.desc()).limit(200).all()
             if not (r.sexo and x.sexo and r.sexo != x.sexo)
             and es_cercano(r.lat, r.lng, r.distrito, x.lat, x.lng, x.distrito, cat.RADIO_COINCIDENCIA_KM)]
    return lista[:limite]


def avisar_reporte(db: Session, r: ReportePerdido):
    """Notifica a quienes siguen a la mascota, a los vecinos de la zona y a avisos que podrían coincidir.
    Una notificación por cuenta (no por perfil) para no repetir avisos."""
    sust, g = sustantivo_especie(r.especie, r.sexo)
    un = "una" if g == "f" else "un"
    lo = "La" if g == "f" else "Lo"
    zona = r.distrito or "tu zona"
    destinos = {}  # usuario_id -> perfil_id

    if r.es_perdido and r.mascota_id:
        for seguidor in (db.query(Usuario).join(Seguimiento, Seguimiento.usuario_id == Usuario.id)
                         .filter(Seguimiento.perfil_id == r.mascota_id)):
            uid, pid = seguidor.id, mascota_para_avisos(seguidor)
            if pid and uid != r.usuario_id and uid not in destinos:
                destinos[uid] = pid
                notificar(db, pid, "perdido", f"🚨 Tu amigo {r.nombre} se perdió en {zona}. ¿{lo} has visto?",
                          f"/perdidos/{r.id}", actor_id=r.mascota_id, clave=f"aviso:{r.id}:{uid}")

    for v in db.query(Perfil).filter(Perfil.usuario_id != r.usuario_id).all():
        if v.usuario_id in destinos or not es_cercano(r.lat, r.lng, r.distrito, v.lat, v.lng, v.distrito,
                                                      cat.RADIO_AVISO_KM):
            continue
        destinos[v.usuario_id] = v.id
        if r.es_perdido:
            texto = f"🚨 Se busca a {r.nombre} ({sust}), se perdió en {zona}. ¿{lo} has visto?"
        else:
            texto = f"🔎 Encontraron {un} {sust} en {zona}. ¿Sabes quién es su familia?"
        notificar(db, v.id, "perdido", texto, f"/perdidos/{r.id}", clave=f"aviso:{r.id}:{v.usuario_id}")

    for x in coincidencias(db, r, limite=20):
        destino = x.mascota_id or x.autor_id
        if not destino:
            continue
        if r.es_perdido:
            texto = f"🚨 Una familia busca a {r.nombre} ({sust}) cerca de donde encontraste una mascota. ¿Será?"
        else:
            texto = f"🔎 Encontraron {un} {sust} en {zona} que podría ser {x.nombre}. Revisa el aviso."
        notificar(db, destino, "perdido", texto, f"/perdidos/{r.id}", clave=f"coincide:{r.id}:{x.id}")
    db.commit()


def aviso_a_datos(r: ReportePerdido) -> dict:
    campos = ["id", "tipo", "nombre", "especie", "raza", "sexo", "color", "descripcion", "foto", "hora", "distrito",
              "referencia", "lat", "lng", "telefono", "recompensa", "mascota_id"]
    d = {c: getattr(r, c) for c in campos}
    d["fecha"] = r.fecha.isoformat() if r.fecha else ""
    return d


async def aplicar_formulario_aviso(db: Session, r: ReportePerdido, form, u: Usuario) -> Optional[str]:
    r.tipo = form.get("tipo") if form.get("tipo") in cat.TIPOS_AVISO else "perdido"
    mascota = None
    if r.tipo == "perdido":
        m = db.get(Perfil, a_int(form.get("mascota_id")) or 0)
        if m and u.es_dueno(m) and m.es_mascota:
            mascota = m
    r.mascota_id = mascota.id if mascota else None
    r.nombre = (form.get("nombre") or "").strip()[:120] or (mascota.nombre if mascota else "")
    if r.tipo == "perdido" and not r.nombre:
        return "Escribe el nombre de tu mascota."
    especie = form.get("especie")
    r.especie = especie if especie in cat.ESPECIES else (mascota.especie if mascota else "otro")
    r.raza = ((form.get("raza") or "").strip() or (mascota.raza if mascota else "") or "")[:120]
    r.sexo = form.get("sexo") if form.get("sexo") in cat.SEXOS else None
    r.color = (form.get("color") or "").strip()[:150]
    r.descripcion = (form.get("descripcion") or "").strip()[:1500]
    fecha = a_fecha(form.get("fecha")) or date.today()
    if fecha > date.today():
        return "La fecha no puede ser futura."
    r.fecha = fecha
    hora = (form.get("hora") or "").strip()
    r.hora = hora[:5] if len(hora) >= 4 else None
    r.distrito = (form.get("distrito") or "").strip()[:120]
    r.referencia = (form.get("referencia") or "").strip()[:250]
    lat, lng = a_float(form.get("lat")), a_float(form.get("lng"))
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        lat = lng = None
    r.lat, r.lng = coordenada_aproximada(lat), coordenada_aproximada(lng)
    if not r.distrito and r.lat is None:
        return "Indica el distrito o marca en el mapa dónde fue."
    telefono = (form.get("telefono") or "").strip()[:60]
    if len(re.sub(r"\D", "", telefono)) < 6:
        return "Deja un teléfono o WhatsApp para que puedan contactarte."
    r.telefono = telefono
    r.recompensa = ((form.get("recompensa") or "").strip()[:120] or None) if r.tipo == "perdido" else None
    try:
        foto = await guardar_imagen(form.get("foto"), "perdidos", 1200)
    except ValueError as e:
        return str(e)
    if foto:
        borrar_archivo(r.foto)
        r.foto = foto
    elif form.get("quitar_foto") == "1":
        borrar_archivo(r.foto)
        r.foto = None
    return None


def requiere_aviso_propio(request: Request, db: Session, rid: int):
    u = requiere_usuario(request, db)
    r = db.get(ReportePerdido, rid)
    if not r or r.usuario_id != u.id:
        raise HTTPException(404)
    return u, r


@app.get("/perdidos", response_class=HTMLResponse)
def perdidos(request: Request, tab: str = "perdido", especie: str = "", distrito: str = "", cerca: str = ""):
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    p = perfil_activo(u, db) if u else None
    if tab not in ("perdido", "encontrado", "reunidos"):
        tab = "perdido"
    conteos = dict(db.query(ReportePerdido.tipo, func.count(ReportePerdido.id))
                   .filter(ReportePerdido.estado == "activo").group_by(ReportePerdido.tipo).all())
    conteos["reunidos"] = db.query(func.count(ReportePerdido.id)).filter(ReportePerdido.estado == "resuelto").scalar()
    q = consulta_avisos(db)
    if tab == "reunidos":
        q = q.filter(ReportePerdido.estado == "resuelto").order_by(ReportePerdido.resuelto_en.desc(),
                                                                   ReportePerdido.id.desc())
    else:
        q = q.filter(ReportePerdido.tipo == tab, ReportePerdido.estado == "activo").order_by(
            ReportePerdido.fecha.desc(), ReportePerdido.id.desc())
    if especie in cat.ESPECIES:
        q = q.filter(ReportePerdido.especie == especie)
    lista = q.limit(300).all()
    if distrito:
        lista = [r for r in lista if normalizar(distrito) in normalizar(r.distrito)]
    radio = a_float(cerca)
    for r in lista:
        r.distancia = distancia_km(p.lat, p.lng, r.lat, r.lng) if p else None
    if p and cerca == "distrito":
        lista = [r for r in lista if p.distrito and normalizar(r.distrito) == normalizar(p.distrito)]
    elif p and radio:
        lista = [r for r in lista if es_cercano(p.lat, p.lng, p.distrito, r.lat, r.lng, r.distrito, radio)]
    return render(request, db, "perdidos.html", u, p, lista=lista[:60], total=len(lista), tab=tab, conteos=conteos,
                  f={"especie": especie, "distrito": distrito, "cerca": cerca})


@app.get("/perdidos/nuevo", response_class=HTMLResponse)
def nuevo_aviso_form(request: Request, tipo: str = "perdido", mascota: Optional[int] = None):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    p = perfil_activo(u, db)
    ultimo = (db.query(ReportePerdido.telefono).filter(ReportePerdido.usuario_id == u.id)
              .order_by(ReportePerdido.id.desc()).first())
    telefono = ultimo[0] if ultimo else (p.telefono if p and p.es_entidad else "")
    datos = {"tipo": tipo if tipo in cat.TIPOS_AVISO else "perdido", "fecha": date.today().isoformat(),
             "especie": "perro", "telefono": telefono or "", "distrito": p.distrito if p else ""}
    elegida = next((m for m in mis_mascotas(u) if m.id == mascota), None)
    if elegida:
        datos.update({"tipo": "perdido", "mascota_id": elegida.id, "nombre": elegida.nombre,
                      "especie": elegida.especie, "raza": elegida.raza, "sexo": elegida.sexo,
                      "distrito": elegida.distrito or datos["distrito"]})
    return render(request, db, "perdido_form.html", u, p, datos=datos, nuevo=True, mascotas=mis_mascotas(u))


@app.post("/perdidos/nuevo")
async def crear_aviso(request: Request):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    p = perfil_activo(u, db)
    form = await request.form()
    repetido = apartar_envio(db, u, form)
    if repetido is not None:
        return RedirectResponse(repetido, 303)
    r = ReportePerdido(usuario_id=u.id, autor_id=p.id if p else None)
    error = await aplicar_formulario_aviso(db, r, form, u)
    if error:
        db.rollback()
        datos = dict(form)
        datos.pop("foto", None)
        return render(request, db, "perdido_form.html", u, p, datos=datos, nuevo=True, mascotas=mis_mascotas(u),
                      error=error)
    db.add(r)
    db.flush()
    marcar_envio(db, form, f"/perdidos/{r.id}")
    db.commit()
    avisar_reporte(db, r)
    n = len(coincidencias(db, r))
    flash(request, "Aviso publicado. Avisamos a los vecinos de la zona y a sus amigos en Pawibook."
          + (f" Hay {n} aviso(s) que podrían coincidir: revísalos abajo." if n else "")
          + " Comparte el enlace para llegar a más personas.")
    return RedirectResponse(f"/perdidos/{r.id}", 303)


@app.get("/perdidos/{rid}", response_class=HTMLResponse)
def ver_aviso(request: Request, rid: int):
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    p = perfil_activo(u, db) if u else None
    r = consulta_avisos(db).filter(ReportePerdido.id == rid).first()
    if not r:
        raise HTTPException(404)
    es_mio = bool(u and r.usuario_id == u.id)
    return render(request, db, "perdido.html", u, p, r=r, es_mio=es_mio, es_admin=bool(u and u.es_admin),
                  parecidos=coincidencias(db, r) if r.activo else [],
                  distancia=distancia_km(p.lat, p.lng, r.lat, r.lng) if p and not es_mio else None,
                  enlace=str(request.url).split("?")[0])


@app.get("/perdidos/{rid}/editar", response_class=HTMLResponse)
def editar_aviso_form(request: Request, rid: int):
    db = obtener_db(request)
    u, r = requiere_aviso_propio(request, db, rid)
    return render(request, db, "perdido_form.html", u, perfil_activo(u, db), datos=aviso_a_datos(r), nuevo=False,
                  mascotas=mis_mascotas(u))


@app.post("/perdidos/{rid}/editar")
async def editar_aviso(request: Request, rid: int):
    db = obtener_db(request)
    u, r = requiere_aviso_propio(request, db, rid)
    form = await request.form()
    error = await aplicar_formulario_aviso(db, r, form, u)
    if error:
        db.rollback()
        datos = dict(form)
        datos.pop("foto", None)
        datos.update({"id": r.id, "foto": r.foto})
        return render(request, db, "perdido_form.html", u, perfil_activo(u, db), datos=datos, nuevo=False,
                      mascotas=mis_mascotas(u), error=error)
    db.commit()
    flash(request, "Aviso actualizado.")
    return RedirectResponse(f"/perdidos/{r.id}", 303)


@app.post("/perdidos/{rid}/resolver")
def resolver_aviso(request: Request, rid: int):
    db = obtener_db(request)
    u, r = requiere_aviso_propio(request, db, rid)
    if r.activo:
        r.estado = "resuelto"
        r.resuelto_en = datetime.now()
        # Buenas noticias para todos los que recibieron la alerta
        avisados = {pid for (pid,) in db.query(Notificacion.perfil_id).filter(
            Notificacion.clave.like(f"aviso:{r.id}:%"))}
        texto = (f"🎉 ¡Buenas noticias! {r.nombre} ya volvió a casa. Gracias por ayudar." if r.es_perdido
                 else "🎉 La mascota encontrada ya volvió con su familia. Gracias por ayudar.")
        for pid in avisados:
            notificar(db, pid, "perdido", texto, f"/perdidos/{r.id}", clave=f"aviso-fin:{r.id}:{pid}")
        flash(request, "¡Qué alegría! 🎉 Marcamos el aviso como resuelto y avisamos a quienes ayudaron a buscar.")
    else:
        r.estado = "activo"
        r.resuelto_en = None
        flash(request, "El aviso está activo otra vez.")
    db.commit()
    return RedirectResponse(f"/perdidos/{r.id}", 303)


@app.post("/perdidos/{rid}/eliminar")
def eliminar_aviso(request: Request, rid: int):
    db = obtener_db(request)
    u = requiere_usuario(request, db)
    r = db.get(ReportePerdido, rid)
    if not r or (r.usuario_id != u.id and not u.es_admin):
        raise HTTPException(404)
    borrar_archivo(r.foto)
    # Las notificaciones de este aviso quedarían con un enlace roto
    db.query(Notificacion).filter(Notificacion.enlace == f"/perdidos/{r.id}").delete(synchronize_session=False)
    db.delete(r)
    db.commit()
    flash(request, "Aviso eliminado.")
    return RedirectResponse("/perdidos", 303)


# =================================================================== administración

# Consulta RUC oficial de la SUNAT (no acepta el RUC en la dirección: el admin lo pega ahí)
CONSULTA_RUC_SUNAT = "https://e-consultaruc.sunat.gob.pe/cl-ti-itmrconsruc/FrameCriterioBusquedaWeb.jsp"


def requiere_admin(request: Request, db: Session) -> Usuario:
    u = requiere_usuario(request, db)
    if not u.es_admin:
        raise HTTPException(404)
    return u


@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request):
    db = obtener_db(request)
    u = requiere_admin(request, db)
    p = perfil_activo(u, db)
    anuncios = db.query(Anuncio).options(selectinload(Anuncio.anunciante)).order_by(
        (Anuncio.estado != "pendiente"), Anuncio.id.desc()).limit(100).all()
    stats = {
        "usuarios": db.query(func.count(Usuario.id)).scalar(),
        "mascotas": db.query(func.count(Perfil.id)).filter(Perfil.tipo == "mascota").scalar(),
        "entidades": db.query(func.count(Perfil.id)).filter(Perfil.tipo == "entidad").scalar(),
        "publicaciones": db.query(func.count(Publicacion.id)).scalar(),
        "anuncios_activos": db.query(func.count(Anuncio.id)).filter(Anuncio.estado == "activo").scalar(),
        "avisos_perdidos": db.query(func.count(ReportePerdido.id)).filter(ReportePerdido.estado == "activo").scalar(),
    }
    entidades = db.query(Perfil).filter(Perfil.tipo == "entidad").all()
    # primero las que esperan revisión (la más antigua arriba), luego sin verificar y al final las verificadas
    entidades.sort(key=lambda e: (e.verificacion != "pendiente", bool(e.verificada),
                                  e.verificacion_fecha or datetime.max, normalizar(e.nombre)))
    por_ruc = {}
    for e in entidades:
        if e.ruc:
            por_ruc.setdefault(e.ruc, []).append(e.nombre)
    lugares = db.query(Lugar).filter(Lugar.osm_id.is_(None)).order_by(Lugar.tipo, Lugar.nombre).all()
    lugares_osm = db.query(Lugar).filter(Lugar.osm_id.isnot(None)).order_by(
        Lugar.oculto.desc(), Lugar.distrito, Lugar.nombre).all()
    return render(request, db, "admin.html", u, p, anuncios=anuncios, stats=stats, entidades=entidades, lugares=lugares,
                  lugares_osm=lugares_osm, por_ruc=por_ruc, consulta_ruc=CONSULTA_RUC_SUNAT,
                  verificaciones=sum(1 for e in entidades if e.verificacion == "pendiente"),
                  repetidos=perfiles_repetidos(db),
                  anuncios_pendientes=sum(1 for a in anuncios if a.estado == "pendiente"))


def perfiles_repetidos(db: Session) -> list:
    """Perfiles de una misma cuenta con el mismo tipo y nombre (los dobles toques de antes de la idempotencia):
    [[{pf, publicaciones, seguidores, vacio}]]. «vacio» = sin publicaciones ni seguidores: se puede borrar."""
    grupos = {}
    for pf in (db.query(Perfil).options(selectinload(Perfil.usuario)).filter(Perfil.oficial.is_(False))
               .order_by(Perfil.id)):
        grupos.setdefault((pf.usuario_id, pf.tipo, normalizar(pf.nombre)), []).append(pf)
    repetidos = [g for g in grupos.values() if len(g) > 1]
    ids = [pf.id for g in repetidos for pf in g]
    if not ids:
        return []
    posts = dict(db.query(Publicacion.perfil_id, func.count(Publicacion.id)).filter(Publicacion.perfil_id.in_(ids))
                 .group_by(Publicacion.perfil_id).all())
    seguidores = dict(db.query(Seguimiento.perfil_id, func.count(Seguimiento.id))
                      .filter(Seguimiento.perfil_id.in_(ids)).group_by(Seguimiento.perfil_id).all())
    return [[{"pf": pf, "publicaciones": posts.get(pf.id, 0), "seguidores": seguidores.get(pf.id, 0),
              "vacio": not posts.get(pf.id) and not seguidores.get(pf.id)} for pf in g] for g in repetidos]


@app.post("/admin/perfil/{pid}/repetido/eliminar")
def admin_eliminar_repetido(request: Request, pid: int):
    """El admin borra un perfil repetido y vacío (queda el otro). Los que tienen publicaciones o seguidores no."""
    db = obtener_db(request)
    u = requiere_admin(request, db)
    grupo = next((g for g in perfiles_repetidos(db) if any(x["pf"].id == pid for x in g)), None)
    fila = next((x for x in grupo or [] if x["pf"].id == pid), None)
    if not fila or not fila["vacio"]:
        flash(request, "Ese perfil ya no está repetido o tiene publicaciones o seguidores: no se borra.", "error")
        return RedirectResponse("/admin#repetidos", 303)
    pf = fila["pf"]
    nombre, duenio = pf.nombre, pf.usuario
    borrar_perfil(db, duenio, pf)
    seguridad.registrar("admin_perfil_repetido_eliminado", request, usuario=u.id, perfil=pid)
    flash(request, f"Se borró el perfil repetido de {nombre}.")
    return RedirectResponse("/admin#repetidos", 303)


@app.post("/admin/anuncio/{aid}/{accion}")
def admin_anuncio(request: Request, aid: int, accion: str):
    db = obtener_db(request)
    u = requiere_admin(request, db)
    a = db.get(Anuncio, aid)
    if not a or accion not in ("aprobar", "rechazar"):
        raise HTTPException(404)
    if accion == "aprobar":
        a.estado = "activo"
        a.fecha_inicio = date.today()
        dias = cat.DURACIONES_ANUNCIO.get(a.plan or "mes", cat.DURACIONES_ANUNCIO["mes"])[1]
        a.fecha_fin = date.today() + timedelta(days=dias)
        notificar(db, a.perfil_id, "anuncio", f"✅ Tu anuncio “{a.titulo}” fue aprobado y ya está visible.", "/business/anuncios")
    else:
        a.estado = "rechazado"
        notificar(db, a.perfil_id, "anuncio", f"Tu anuncio “{a.titulo}” no fue aprobado. Revisa las condiciones.",
                  "/business/anuncios")
    db.commit()
    seguridad.registrar(f"admin_anuncio_{accion}", request, usuario=u.id, anuncio=aid, perfil=a.perfil_id)
    return RedirectResponse("/admin", 303)


@app.post("/admin/perfil/{pid}/verificacion/{accion}")
async def admin_verificacion(request: Request, pid: int, accion: str):
    """Verificar = el admin revisó el RUC en la SUNAT (activo y del negocio). Solo da el ✓ y prioridad en búsquedas."""
    db = obtener_db(request)
    u = requiere_admin(request, db)
    pf = db.get(Perfil, pid)
    if not pf or not pf.es_entidad or accion not in ("aprobar", "rechazar", "quitar"):
        raise HTTPException(404)
    if accion == "aprobar":
        if not ruc_valido(pf.ruc):
            flash(request, f"{pf.nombre} no tiene un RUC válido: la verificación es con RUC.", "error")
            return RedirectResponse("/admin#entidades", 303)
        pf.verificada, pf.verificacion, pf.verificacion_nota = True, None, None
        texto = "✅ ¡Tu negocio está verificado! Las familias ya ven el ✓ junto a su nombre."
    elif accion == "rechazar":
        nota = (await request.form()).get("nota") or ""
        pf.verificada, pf.verificacion = False, "rechazada"
        pf.verificacion_nota = " ".join(nota.split())[:300] or "No pudimos confirmar el RUC en la SUNAT."
        texto = f"No pudimos verificar tu negocio: {pf.verificacion_nota} Revisa tu RUC y vuelve a enviarlo."
    else:
        pf.verificada, pf.verificacion, pf.verificacion_nota = False, None, None
        texto = "Se quitó la verificación de tu negocio. Puedes volver a pedirla desde tu panel con tu RUC."
    notificar(db, pf.id, "verificacion", texto, "/business/#verificacion")
    db.commit()
    seguridad.registrar(f"admin_verificacion_{accion}", request, usuario=u.id, perfil=pid)
    flash(request, {"aprobar": f"{pf.nombre} quedó verificado.", "rechazar": f"Se avisó a {pf.nombre} del rechazo.",
                    "quitar": f"Se quitó la verificación de {pf.nombre}."}[accion])
    return RedirectResponse("/admin#entidades", 303)


@app.post("/admin/lugar")
async def admin_lugar(request: Request):
    db = obtener_db(request)
    u = requiere_admin(request, db)
    form = await request.form()
    lat, lng = a_float(form.get("lat")), a_float(form.get("lng"))
    nombre = (form.get("nombre") or "").strip()[:150]
    if not nombre or lat is None or lng is None:
        flash(request, "El lugar necesita nombre y ubicación en el mapa.", "error")
        return RedirectResponse("/admin#lugares", 303)
    db.add(Lugar(nombre=nombre, tipo=form.get("tipo") if form.get("tipo") in cat.TIPOS_LUGAR else "otro",
                 direccion=(form.get("direccion") or "").strip()[:250], distrito=(form.get("distrito") or "").strip()[:120],
                 descripcion=(form.get("descripcion") or "").strip()[:500], lat=lat, lng=lng))
    db.commit()
    seguridad.registrar("admin_lugar_agregado", request, usuario=u.id, lugar=nombre)
    flash(request, f"Lugar “{nombre}” agregado al mapa.")
    return RedirectResponse("/admin#lugares", 303)


@app.post("/admin/lugar/{lid}/eliminar")
def admin_lugar_eliminar(request: Request, lid: int):
    db = obtener_db(request)
    u = requiere_admin(request, db)
    l = db.get(Lugar, lid)
    if l and l.osm_id:  # viene de OpenStreetMap: se oculta (borrado volvería en la próxima carga)
        l.oculto = not l.oculto
        db.commit()
        seguridad.registrar("admin_lugar_oculto" if l.oculto else "admin_lugar_visible", request, usuario=u.id,
                            lugar=lid)
        flash(request, f"{l.nombre} {'ya no se muestra' if l.oculto else 'vuelve a mostrarse'} en el mapa.")
        return RedirectResponse("/admin#lugares-osm", 303)
    if l:
        db.delete(l)
        db.commit()
        seguridad.registrar("admin_lugar_eliminado", request, usuario=u.id, lugar=lid)
    return RedirectResponse("/admin#lugares", 303)


# =================================================================== notificaciones

@app.get("/notificaciones", response_class=HTMLResponse)
def notificaciones(request: Request):
    db = obtener_db(request)
    u, p = requiere_perfil(request, db)
    ids = [x.id for x in u.mis_perfiles if x.es_mascota]  # las de los negocios están en su panel de Negocios
    lista = (db.query(Notificacion).options(selectinload(Notificacion.actor), selectinload(Notificacion.perfil))
             .filter(Notificacion.perfil_id.in_(ids)).order_by(Notificacion.id.desc()).limit(100).all())
    nuevas = {n.id for n in lista if not n.leida}
    if nuevas:
        db.query(Notificacion).filter(Notificacion.id.in_(nuevas)).update({"leida": True}, synchronize_session=False)
        db.commit()
    return render(request, db, "notificaciones.html", u, p, lista=lista, nuevas=nuevas, varios=len(ids) > 1)


# =================================================================== asistente

@app.post("/api/asistente")
async def api_asistente(request: Request):
    db = obtener_db(request)
    u = usuario_sesion(request, db)
    if not u:
        raise HTTPException(401, "Inicia sesión para hablar con Pawi.")
    # Cada mensaje puede generar varias llamadas a OpenAI.
    seguridad.limitar(request, "pawi", f"u:{u.id}", LIMITE_PAWI_POR_MINUTO, 60,
                      "Pawi necesita un respiro. Espera un minuto antes de enviar otro mensaje.")
    seguridad.limitar(request, "pawi-dia", f"u:{u.id}", LIMITE_PAWI_POR_DIA, 86400,
                      "Llegaste al límite de mensajes con Pawi por hoy. Vuelve mañana.")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Mensaje no válido.")
    if not isinstance(body, dict):
        raise HTTPException(400, "Mensaje no válido.")
    mensaje = body.get("mensaje")
    mensaje = (mensaje if isinstance(mensaje, str) else "").strip()
    if not mensaje:
        raise HTTPException(400, "Escribe un mensaje.")
    historial = body.get("historial") if isinstance(body.get("historial"), list) else []
    historial = [m for m in historial if isinstance(m, dict)]
    return StreamingResponse(
        asistente.generar_respuesta(mensaje, historial, u.id, u.perfil_activo_id,
                                   metricas.dispositivo_de(request.headers.get("user-agent", ""))),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# =================================================================== arranque

def inicializar():
    import migrar_bd
    migrar_bd.migrar()  # crea tablas nuevas y, si hace falta, respalda la base y agrega columnas
    import seed
    seed.asegurar_admin()
    if os.getenv("PAWIBOOK_DEMO", "1") != "0":
        seed.cargar_demo_si_vacio()  # antes que la cuenta oficial: solo carga la demo si no hay ningún perfil
        seed.complementar_demo()
    if seed.asegurar_cuenta_oficial(url_publica()):
        print("  Cuenta oficial «Pawibook» creada con sus primeros consejos (la maneja el admin en Negocios).")
    with SessionLocal() as db:  # las claves de los formularios solo sirven unos minutos: se guardan 7 días
        db.query(EnvioFormulario).filter(EnvioFormulario.creado < datetime.now() - timedelta(days=7)).delete()
        db.query(VistaPublicacion).filter(VistaPublicacion.primera_vez < datetime.now() - timedelta(days=90)).delete()
        db.commit()
    if os.getenv("PAWIBOOK_COMUNICADOS", "1") != "0":
        for clave in seed.publicar_comunicados(url_publica()):
            print(f"  Comunicado «{clave}» publicado como la cuenta oficial.")
    with SessionLocal() as db:  # hashtags de las publicaciones que no pasaron por crear_publicacion (demo, consejos…)
        if n := etiquetas.indexar_faltantes(db):
            print(f"  Hashtags indexados en {n} publicaciones.")
    import lugares_osm
    with SessionLocal() as db:
        cuenta = lugares_osm.cargar(db)  # locales reales de Lima (OpenStreetMap) para el mapa
    if any(cuenta.values()):
        print(f"  Locales de OpenStreetMap: {cuenta['agregados']} nuevos, {cuenta['cambiados']} actualizados, "
              f"{cuenta['quitados']} quitados.")


# Rutas del portal Negocios (negocios.py), de las citas en línea (citas.py) y de las calificaciones (resenas.py).
# Van al final: usan las funciones de este módulo.
negocios.instalar(app, sys.modules[__name__])
citas.instalar(app, sys.modules[__name__])
resenas.instalar(app, sys.modules[__name__])
metricas.instalar(app, sys.modules[__name__])  # panel /superadmin
familia.instalar(app, sys.modules[__name__])  # mascotas con varios dueños
push.instalar(app, sys.modules[__name__])  # notificaciones push, service worker y manifiesto
etiquetas.instalar(app, sys.modules[__name__])  # @menciones, /hashtag/{tema} y /api/menciones


def iniciar_ngrok(puerto: int, variable: str = "NGROK_DOMAIN") -> Optional[str]:
    """Abre un túnel. Pawibook Negocios con URL propia necesita un segundo dominio (NGROK_DOMAIN_NEGOCIOS), que en
    ngrok es de pago: el plan gratis tiene un solo dominio. Sin él, Negocios queda en <enlace público>/business."""
    try:
        from pyngrok import conf, ngrok
    except ImportError:
        print("  [ngrok] Falta pyngrok. Instálalo con:  python -m pip install pyngrok")
        return None
    token = os.getenv("NGROK_AUTHTOKEN", "").strip()
    if token:
        ngrok.set_auth_token(token)
    opciones = {}
    dominio = os.getenv(variable, "").strip().replace("https://", "").replace("http://", "").strip("/")
    if dominio:
        opciones["domain"] = dominio
    try:
        conf.get_default().monitor_thread = False
        tunel = ngrok.connect(str(puerto), "http", **opciones)
        return tunel.public_url.replace("http://", "https://")
    except Exception as e:
        texto = str(e)
        print("\n  [ngrok] No se pudo abrir el túnel:\n   ", texto[:400])
        if "ERR_NGROK_108" in texto or "simultaneous" in texto:
            print("   -> Ya hay otra sesión de ngrok abierta (¿la web UFI?). La cuenta gratuita permite una sola.")
        elif "authtoken" in texto.lower() or "ERR_NGROK_4018" in texto:
            print("   -> Configura tu token:  ngrok config add-authtoken TU_TOKEN   (o NGROK_AUTHTOKEN en .env)")
        elif dominio:
            print(f"   -> Revisa que el dominio {dominio} pertenezca a tu cuenta de ngrok y no esté en uso.")
        print("   La web sigue funcionando en modo local.\n")
        return None


def copiar_portapapeles(texto: str):
    if sys.platform.startswith("win"):
        try:
            import subprocess
            subprocess.run("clip", input=texto, text=True, shell=True, check=False)
            return True
        except Exception:
            return False
    return False


if __name__ == "__main__":
    import argparse
    import threading
    import webbrowser

    import uvicorn

    parser = argparse.ArgumentParser(description="Servidor Pawibook")
    parser.add_argument("--ngrok", action="store_true", help="Publicar con ngrok")
    parser.add_argument("--abrir", action="store_true", help="Abrir el navegador al iniciar")
    args = parser.parse_args()

    host = os.getenv("PAWIBOOK_HOST", "127.0.0.1")
    url_local = f"http://localhost:{PUERTO}"

    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        en_uso = s.connect_ex(("127.0.0.1", PUERTO)) == 0
    if en_uso:
        print(f"\n  El puerto {PUERTO} ya está en uso: ¿Pawibook ya está abierto en otra ventana?")
        print(f"  Abre {url_local} o cambia PAWIBOOK_PUERTO en el archivo .env.\n")
        if args.abrir:
            webbrowser.open(url_local)
        sys.exit(1)

    inicializar()
    enlace_tunel = iniciar_ngrok(PUERTO) if args.ngrok else None
    enlace_negocios = None
    if enlace_tunel:
        URL_TUNEL = enlace_tunel  # los correos (recuperar contraseña) enlazan aquí
        ORIGENES_PERMITIDOS.add(enlace_tunel.rstrip("/").lower())
        if os.getenv("NGROK_DOMAIN_NEGOCIOS", "").strip():
            enlace_negocios = iniciar_ngrok(PUERTO, "NGROK_DOMAIN_NEGOCIOS")
            if enlace_negocios:
                portales.TUNEL_NEGOCIOS = enlace_negocios
                ORIGENES_PERMITIDOS.add(enlace_negocios.rstrip("/").lower())
            else:
                print("   Pawibook Negocios queda en el mismo enlace, en /business.\n")
    local_negocios = portales.url_negocios_configurada() or f"http://business.localhost:{PUERTO}"

    print("\n" + "=" * 70)
    print("  PAWIBOOK - red social para mascotas")
    print("=" * 70)
    print(f"  Pawibook (familias)  local:   {url_local}")
    print(f"  Pawibook Negocios    local:   {local_negocios}  (o {url_local}/business)")
    if enlace_tunel:
        copiado = copiar_portapapeles(enlace_tunel)
        print(f"  Pawibook (familias)  público: {enlace_tunel}" + ("  (copiado)" if copiado else ""))
        print(f"  Pawibook Negocios    público: {enlace_negocios or enlace_tunel.rstrip('/') + '/business'}")
        print("  ngrok muestra un aviso la primera vez: pulsa 'Visit Site'.")
    print(f"  Asistente Pawi: {'activo' if asistente.disponible() else 'sin configurar (falta OPENAI_API_KEY en .env)'}")
    print(f"  Correos (Resend): {'activo · ' + correos.remitente() if correos.configurado() else 'sin configurar (falta RESEND_API_KEY en .env)'}")
    print(f"  Enlaces en correos: {url_publica()}")
    print("  Para detener: Ctrl+C o cierra esta ventana.")
    print("=" * 70 + "\n")

    if args.abrir:
        threading.Timer(1.5, webbrowser.open, [url_local]).start()
    try:
        # Solo se confía en X-Forwarded-For/Proto cuando la conexión viene de este mismo equipo (el agente de
        # ngrok). Con "*" cualquier visitante podría inventarse su IP y saltarse los límites de intentos.
        uvicorn.run(app, host=host, port=PUERTO, proxy_headers=True, forwarded_allow_ips="127.0.0.1,::1",
                    access_log=False, server_header=False)
    finally:
        if enlace_tunel:
            try:
                from pyngrok import ngrok
                ngrok.kill()
            except Exception:
                pass
