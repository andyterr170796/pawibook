"""Métricas de Pawibook y el panel del superadmin (/superadmin).

Visitas propias, sin servicios externos ni cookies:
- ContadorVisitas (middleware ASGI, dentro de PortalPorHost para ver las rutas ya traducidas) cuenta cada página
  HTML que se abre (GET con respuesta 200, o un error 4xx/5xx) por día, ruta de FastAPI («/p/{handle}», no cada
  perfil), tipo de dispositivo y si había sesión. No cuenta archivos, la API ni redirecciones.
- Visitantes únicos por día: un HMAC de la IP y el navegador con una clave que cambia cada día (no se puede volver
  a la IP ni seguir a alguien entre días). Se borran a los RETENCION_DIAS días. Los bots no cuentan como visitantes.
- Bots: los que lo dicen en el navegador (BOT), los que no mandan Accept-Language (todo navegador real lo manda) y
  los que piden direcciones típicas de quien busca fallas (SONDEO: /wp-login.php, /.env...), que se guardan juntos
  como «(sondeo)».
- Errores: «(error 404) /p/{handle}» si la dirección es de una página de Pawibook (un perfil que ya no existe); si no
  es de ninguna, solo su primer tramo («(error 404) /promo/…»), sin números ni la consulta: se ve qué falla sin
  guardar datos de nadie. Máx. MAX_TRAMOS_DIA tramos distintos por día (el resto va a «/(otras)»).
- Los contadores se juntan en memoria y se guardan cada INTERVALO segundos (y al apagar el servidor), con
  «INSERT ... ON CONFLICT» para sumar sin leer antes.

Panel: solo las cuentas cuyos correos están en PAWIBOOK_SUPERADMIN, separados por comas (.env / Azure; nunca
escritos en el código: el repo es público). Para cualquier otra persona, incluso administradores, /superadmin no existe (404).
"""
import hashlib
import hmac
import os
import re
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func
from sqlalchemy.dialects import postgresql, sqlite
from starlette.routing import Match

import catalogos as cat
import seguridad
from models import (
    AgendaCitas, Cita, Comentario, CuentaSocial, Historia, MascotaAdopcion, MeGusta, Perfil, Publicacion,
    ReportePerdido, Resena, SessionLocal, Seguimiento, SolicitudAdopcion, Usuario, VisitaDiaria, VisitanteDiario,
    UsoPawiDiario, engine,
)

router = APIRouter()
m = None  # módulo principal (main.py); lo fija instalar()

INTERVALO = int(os.getenv("PAWIBOOK_METRICAS_SEG", "60"))  # 0 = solo se guardan al llamar a guardar()
RETENCION_DIAS = 30
PERIODOS = (7, 30, 90)
IGNORAR = ("/static/", "/uploads/", "/api/", "/salud", "/favicon", "/apple-touch-icon", "/robots", "/superadmin")

BOT = re.compile(r"bot\b|bot/|crawl|spider|slurp|facebookexternalhit|meta-externalagent|whatsapp|telegram|"
                 r"preview|curl|wget|python|httpx|go-http|java/|okhttp|monitor|uptime|headless|lighthouse|"
                 r"kube-probe|scan", re.I)
NAVEGADORES = (  # en orden: el primero que coincide
    ("Facebook / Instagram", re.compile(r"FBAN|FBAV|Instagram")),
    ("Edge", re.compile(r"Edg[A]?/")),
    ("Samsung Internet", re.compile(r"SamsungBrowser")),
    ("Opera", re.compile(r"OPR/|Opera")),
    ("Firefox", re.compile(r"Firefox|FxiOS")),
    ("Chrome", re.compile(r"Chrome|CriOS")),
    ("Safari", re.compile(r"Safari")),
)
SISTEMAS = (
    ("Android", re.compile(r"Android")),
    ("iOS", re.compile(r"iPhone|iPad|iPod")),
    ("Windows", re.compile(r"Windows")),
    ("ChromeOS", re.compile(r"CrOS")),
    ("macOS", re.compile(r"Mac OS X|Macintosh")),
    ("Linux", re.compile(r"Linux")),
)
# Direcciones que piden los programas que recorren internet buscando fallas (WordPress, paneles, archivos de
# configuración o copias de la base). Solo se miran si la página no existe: aunque digan ser un navegador, no son
# personas. Se guardan juntas como «(sondeo)» (si no, llenarían el panel con miles de direcciones distintas).
SONDEO = re.compile(
    r"\.(?:php\d?|aspx?|ashx|asmx|axd|jspa?|do|action|cgi|pl|env|git|svn|hg|sql|sqlite3?|db|mdb|bak|backup|old|orig|"
    r"save|swp|ini|ya?ml|toml|xml|json|zip|tar|t?gz|bz2|rar|7z|log|conf|cfg|config|py|rb|sh|pem|key|crt|ds_store|"
    r"htaccess|htpasswd)(?:$|[/.~;])"
    r"|^/(?:\.|_|(?:wp|wordpress|cgi-bin|phpmyadmin|pma|myadmin|mysql|vendor|boaform|actuator|solr|owa|ecp|"
    r"autodiscover|remote|webui|hnap1|console|manager|server-status|xmlrpc|telescope|debug|geoserver|cdn-cgi|druid|"
    r"jenkins|nacos|hudson|containers|developmentserver|bitrix|magento|joomla|administrator|phpinfo|shell|cgi|"
    r"laravel|storage|backup|bak|cms|sites|dns-query|global-protect|sslvpn|ssl-vpn|dana-na|vpn|ftp|horde|"
    r"roundcube|webmail|zabbix|grafana|kibana|elfinder|fckeditor|ckeditor|tinymce|filemanager|uploadify)"
    r"(?=$|[/._-]))", re.I)
MAX_TRAMOS_DIA = 200
DISPOSITIVOS = {"movil": "Celular", "pc": "Computadora", "tablet": "Tablet", "bot": "Bots y vistas previas"}
DISPOSITIVOS_PAWI = {k: DISPOSITIVOS[k] for k in ("movil", "pc", "tablet")}
DISPOSITIVOS_PAWI["otro"] = "Sin identificar"
NOMBRES_RUTAS = {
    "/": "Inicio", "/p/{handle}": "Perfil", "/p/{handle}/fotos": "Fotos de un perfil", "/buscar": "Buscar",
    "/mapa": "Mapa", "/amigos": "Amigos", "/calendario": "Calendario", "/citas": "Mis citas",
    "/p/{handle}/cita": "Reservar cita", "/adopciones": "Adopciones", "/adopciones/{aid}": "Ficha de adopción",
    "/perdidos": "Perdidos y encontrados", "/perdidos/{rid}": "Aviso de perdido", "/perdidos/nuevo": "Nuevo aviso",
    "/pareja": "Pareja", "/trivia": "Trivia", "/trivia/{tema}": "Trivia por tema", "/pet-friendly": "Pet friendly",
    "/notificaciones": "Notificaciones", "/mis-perfiles": "Mis mascotas", "/personal": "Personal",
    "/perfil/nuevo": "Crear mascota", "/perfil/{pid}/editar": "Editar mascota", "/cuenta": "Mi cuenta",
    "/login": "Entrar", "/registro": "Crear cuenta", "/recuperar": "Recuperar contraseña",
    "/verificar/pendiente": "Confirmar correo", "/verificar": "Enlace de confirmación", "/privacidad": "Privacidad",
    "/admin": "Administración", "/business/": "Negocios: panel o portada", "/business/login": "Negocios: entrar",
    "/business/registro": "Negocios: registro", "/business/publicaciones": "Negocios: publicaciones",
    "/business/catalogo": "Negocios: catálogo", "/business/citas": "Negocios: citas",
    "/business/resenas": "Negocios: calificaciones", "/business/anuncios": "Negocios: anuncios",
    "/business/adopciones": "Negocios: adopciones", "/business/perfil/nuevo": "Negocios: crear negocio",
    "/business/perfil/{pid}/editar": "Negocios: editar perfil",
}

_candado = threading.Lock()
_vistas = Counter()       # (fecha, ruta, dispositivo, sesion) -> vistas
_visitantes = {}          # (fecha, huella) -> (dispositivo, sistema, navegador), por guardar
_vistos_hoy = set()       # huellas ya contadas (evita guardarlas de nuevo); se vacía al cambiar el día
_tramos_hoy = set()       # primeros tramos de direcciones que no existen, ya guardados hoy (máx. MAX_TRAMOS_DIA)
_dia_vistos = None
_ultimo_guardado = time.monotonic()
_guardando = threading.Lock()
_ultima_limpieza = None


def instalar(app, modulo_principal):
    global m
    m = modulo_principal
    app.include_router(router)
    app.router.on_shutdown.append(guardar)  # al apagar (nueva versión) no se pierde el último minuto


# =================================================================== quién es el superadmin

def correos_superadmin() -> set:
    """Correos de PAWIBOOK_SUPERADMIN, separados por comas («a@x.com, b@y.com»)."""
    return {c.strip().lower() for c in os.getenv("PAWIBOOK_SUPERADMIN", "").split(",") if "@" in c}


def es_superadmin(u: Optional[Usuario]) -> bool:
    """Solo las cuentas cuyo correo (confirmado) está en PAWIBOOK_SUPERADMIN. Sin la variable, nadie."""
    return bool(u and u.correo_verificado and (u.email or "").strip().lower() in correos_superadmin())


# =================================================================== clasificar la visita

def dispositivo_de(ua: str) -> str:
    if not ua or BOT.search(ua):
        return "bot"
    if re.search(r"iPad|Tablet|PlayBook|Silk", ua) or ("Android" in ua and "Mobile" not in ua):
        return "tablet"
    if re.search(r"Mobi|iPhone|iPod|Android|Windows Phone", ua):
        return "movil"
    return "pc"


def sistema_de(ua: str) -> str:
    return next((nombre for nombre, patron in SISTEMAS if patron.search(ua or "")), "Otro")


def navegador_de(ua: str) -> str:
    return next((nombre for nombre, patron in NAVEGADORES if patron.search(ua or "")), "Otro")


def ruta_de(scope) -> str:
    """La ruta de FastAPI que atendió la petición («/p/{handle}»), para agrupar y no guardar datos de nadie.
    FastAPI la deja en scope["route"] (también la de los routers incluidos, como Negocios); si no, se busca."""
    elegida = getattr(scope.get("route"), "path", None)
    if elegida:
        return elegida
    app = scope.get("app")
    for route in getattr(app, "routes", []):
        if getattr(route, "path", None) is None or not hasattr(route, "methods"):
            continue
        coincide, _ = route.matches(scope)
        if coincide == Match.FULL:
            return route.path
    return ""


def camino(scope) -> str:
    """La dirección pedida, sin «/business» (en business.pawibook.com las rutas llevan ese prefijo por dentro)."""
    ruta = scope.get("path") or "/"
    return ruta[len("/business"):] if ruta.startswith("/business/") else ruta


def primer_tramo(scope) -> str:
    """«/promo/…» de «/promo/2024/rocky»: solo letras, números (como {n}), punto, guion y guion bajo, máx. 40."""
    ruta = scope.get("path") or "/"
    tramos = [t for t in ruta.split("/") if t]
    if not tramos:
        return "/"
    largo = 2 if tramos[0] == "business" and len(tramos) > 1 else 1  # Negocios en un solo dominio (/business/x)
    limpio = "/" + "/".join(re.sub(r"\d+", "{n}", re.sub(r"[^\w.-]", "", t, flags=re.A))[:40] or "?"
                            for t in tramos[:largo])
    return limpio + ("/…" if len(tramos) > largo else "")


def huella(ip: str, ua: str, dia: date) -> str:
    clave = hmac.new(m.CLAVE_SECRETA.encode(), f"metricas:{dia.isoformat()}".encode(), hashlib.sha256).digest()
    return hmac.new(clave, f"{ip}|{ua}".encode(), hashlib.sha256).hexdigest()[:16]


def registrar_visita(scope, estado: int):
    global _dia_vistos
    cabeceras = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
    ua = cabeceras.get("user-agent", "")[:400]
    disp = dispositivo_de(ua)
    if not cabeceras.get("accept-language"):  # todo navegador lo manda; los programas que dicen ser uno, no siempre
        disp = "bot"
    hoy = date.today()
    ruta = ruta_de(scope)
    tramo = None
    if estado >= 400:
        if not ruta and SONDEO.search(camino(scope)):
            ruta, disp = "(sondeo)", "bot"
        elif ruta:
            ruta = f"(error {estado}) {ruta}"
        else:
            tramo = primer_tramo(scope)
    elif not ruta:
        return
    sesion = bool((scope.get("session") or {}).get("uid"))
    with _candado:
        if _dia_vistos != hoy:
            _vistos_hoy.clear()
            _tramos_hoy.clear()
            _dia_vistos = hoy
        if tramo is not None:
            if tramo not in _tramos_hoy and len(_tramos_hoy) >= MAX_TRAMOS_DIA:
                tramo = "/(otras)"
            _tramos_hoy.add(tramo)
            ruta = f"(error {estado}) {tramo}"
        _vistas[(hoy, ruta[:120], disp, sesion)] += 1
        if disp == "bot":
            return
        h = huella(seguridad.ip_cliente(Request(scope)), ua, hoy)
        if h not in _vistos_hoy:
            _vistos_hoy.add(h)
            _visitantes[(hoy, h)] = (disp, sistema_de(ua), navegador_de(ua)[:30])


class ContadorVisitas:
    """Middleware ASGI: cuenta las páginas HTML abiertas (ver el docstring del módulo)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "GET" or scope["path"].startswith(IGNORAR):
            return await self.app(scope, receive, send)
        respuesta = {}

        async def enviar(mensaje):
            if mensaje["type"] == "http.response.start":
                respuesta["estado"] = mensaje["status"]
                tipo = dict(mensaje.get("headers") or []).get(b"content-type", b"")
                respuesta["html"] = tipo.startswith(b"text/html")
            await send(mensaje)

        await self.app(scope, receive, enviar)
        estado = respuesta.get("estado", 0)
        if respuesta.get("html") and (estado == 200 or estado >= 400):
            try:
                registrar_visita(scope, estado)
            except Exception as e:  # contar nunca debe romper una página
                seguridad.registrar("metricas_error", error=type(e).__name__)
            if INTERVALO > 0 and time.monotonic() - _ultimo_guardado > INTERVALO:
                threading.Thread(target=guardar, daemon=True).start()


# =================================================================== guardar en la base

def _insertar():
    return postgresql.insert if engine.dialect.name == "postgresql" else sqlite.insert


def guardar():
    """Pasa los contadores de memoria a la base (sumando). No lanza errores."""
    global _ultimo_guardado, _ultima_limpieza
    if not _guardando.acquire(blocking=False):
        return
    try:
        with _candado:
            vistas, visitantes = dict(_vistas), dict(_visitantes)
            _vistas.clear()
            _visitantes.clear()
            _ultimo_guardado = time.monotonic()
        if not vistas and not visitantes and _ultima_limpieza == date.today():
            return
        insertar = _insertar()
        with SessionLocal() as db:
            if vistas:
                tabla = VisitaDiaria.__table__
                orden = insertar(tabla).values([
                    {"fecha": f, "ruta": r, "dispositivo": d, "sesion": s, "vistas": n}
                    for (f, r, d, s), n in vistas.items()])
                db.execute(orden.on_conflict_do_update(index_elements=["fecha", "ruta", "dispositivo", "sesion"],
                                                       set_={"vistas": tabla.c.vistas + orden.excluded.vistas}))
            if visitantes:
                db.execute(insertar(VisitanteDiario.__table__).values([
                    {"fecha": f, "huella": h, "dispositivo": d, "sistema": s, "navegador": n}
                    for (f, h), (d, s, n) in visitantes.items()]).on_conflict_do_nothing())
            if _ultima_limpieza != date.today():  # una vez al día: las huellas viejas se borran
                db.query(VisitanteDiario).filter(
                    VisitanteDiario.fecha < date.today() - timedelta(days=RETENCION_DIAS)).delete()
                _ultima_limpieza = date.today()
            db.commit()
    except Exception as e:
        seguridad.registrar("metricas_error", error=type(e).__name__)
    finally:
        _guardando.release()


def reiniciar():
    """Para las pruebas: olvida lo que está en memoria."""
    global _dia_vistos, _ultima_limpieza
    with _candado:
        _vistas.clear()
        _visitantes.clear()
        _vistos_hoy.clear()
        _tramos_hoy.clear()
        _dia_vistos = _ultima_limpieza = None


# =================================================================== el panel

def registrar_consulta_pawi(fecha: date, dispositivo: str, costos: list):
    if dispositivo not in DISPOSITIVOS_PAWI:
        dispositivo = "otro"
    insertar = postgresql.insert if engine.dialect.name == "postgresql" else sqlite.insert
    tabla = UsoPawiDiario.__table__
    orden = insertar(tabla).values(
        fecha=fecha, dispositivo=dispositivo, consultas=1,
        costo_nanousd=sum(c for c in costos if c is not None),
        llamadas_sin_costo=costos.count(None),
    )
    orden = orden.on_conflict_do_update(index_elements=["fecha", "dispositivo"], set_={
        campo: tabla.c[campo] + orden.excluded[campo]
        for campo in ("consultas", "costo_nanousd", "llamadas_sin_costo")
    })
    with SessionLocal.begin() as db:
        db.execute(orden)


def datos_pawi(db, dias: int) -> dict:
    hoy = date.today()
    desde = hoy - timedelta(days=dias - 1)
    filas = db.query(UsoPawiDiario).filter(UsoPawiDiario.fecha.between(desde, hoy)).all()
    por_dia = {(f.fecha, f.dispositivo): (f.consultas, f.costo_nanousd) for f in filas}
    serie = []
    for i in range(dias):
        fecha = desde + timedelta(days=i)
        valores = {d: por_dia.get((fecha, d), (0, 0)) for d in DISPOSITIVOS_PAWI}
        serie.append({"fecha": fecha, "valores": valores, "consultas": sum(v[0] for v in valores.values()),
                      "costo": sum(v[1] for v in valores.values())})
    return {
        "serie": serie, "dispositivos": DISPOSITIVOS_PAWI,
        "consultas": sum(s["consultas"] for s in serie), "costo": sum(s["costo"] for s in serie),
        "tope_consultas": max(s["consultas"] for s in serie), "tope_costo": max(s["costo"] for s in serie),
        "sin_costo": sum(f.llamadas_sin_costo for f in filas),
    }

def _barras(conteo: dict, total: int = None, etiquetas: dict = None) -> list:
    """[(etiqueta, valor, %)] de mayor a menor."""
    total = total if total is not None else sum(conteo.values())
    return [((etiquetas or {}).get(k, k), v, round(100 * v / total, 1) if total else 0)
            for k, v in sorted(conteo.items(), key=lambda x: -x[1])]


def errores_por_ruta(errores: Counter) -> list:
    """[{estado, ruta, nombre, vistas}] de «(error 404) /p/{handle}» (los viejos, «(error 404)», sin detalle)."""
    paginas = {getattr(r, "path", None) for r in getattr(getattr(m, "app", None), "routes", [])}
    lista = []
    for clave, n in errores.most_common(30):
        hallado = re.match(r"\(error (\d+)\)\s*(.*)", clave)
        estado, ruta = (hallado.group(1), hallado.group(2)) if hallado else ("?", clave)
        if not ruta:
            nombre = "Sin detalle (antes de que se guardara la dirección)"
        elif ruta == "/(otras)":
            nombre = "Otras direcciones que no existen"
        elif ruta in paginas:  # una página de Pawibook que respondió con error (p. ej., un perfil borrado)
            nombre = NOMBRES_RUTAS.get(ruta, ruta)
        else:
            nombre = "Dirección que no existe"
        lista.append({"estado": estado, "ruta": ruta, "nombre": nombre, "vistas": n})
    return lista


def datos_visitas(db, dias: int) -> dict:
    hoy = date.today()
    desde = hoy - timedelta(days=dias - 1)
    filas = (db.query(VisitaDiaria.fecha, VisitaDiaria.ruta, VisitaDiaria.dispositivo, VisitaDiaria.sesion,
                      VisitaDiaria.vistas).filter(VisitaDiaria.fecha >= desde).all())
    personas = [f for f in filas if f.dispositivo != "bot"]
    por_dia, por_ruta, por_disp, errores = Counter(), Counter(), Counter(), Counter()
    movil_ruta, con_sesion, sondeos = Counter(), 0, 0
    for f in filas:
        por_disp[f.dispositivo] += f.vistas
        if f.ruta == "(sondeo)":
            sondeos += f.vistas
    for f in personas:
        if f.ruta.startswith("(error"):
            errores[f.ruta] += f.vistas
            continue
        por_dia[f.fecha] += f.vistas
        por_ruta[f.ruta] += f.vistas
        if f.dispositivo == "movil":
            movil_ruta[f.ruta] += f.vistas
        if f.sesion:
            con_sesion += f.vistas
    visitantes = (db.query(VisitanteDiario.fecha, VisitanteDiario.dispositivo, VisitanteDiario.sistema,
                           VisitanteDiario.navegador).filter(VisitanteDiario.fecha >= desde).all())
    vis_dia = Counter(v.fecha for v in visitantes)
    vistas_total = sum(por_dia.values())
    serie = []
    for i in range(dias):
        d = desde + timedelta(days=i)
        serie.append({"fecha": d, "vistas": por_dia.get(d, 0), "visitantes": vis_dia.get(d, 0)})
    tope = max([s["vistas"] for s in serie] + [1])
    rutas = [{"ruta": r, "nombre": NOMBRES_RUTAS.get(r, r), "vistas": n,
              "pct": round(100 * n / vistas_total, 1) if vistas_total else 0,
              "movil": round(100 * movil_ruta[r] / n) if n else 0}
             for r, n in por_ruta.most_common(20)]
    sin_bots = {k: v for k, v in por_disp.items() if k != "bot"}
    return {
        "dias": dias, "desde": desde, "serie": serie, "tope": tope, "vistas": vistas_total,
        "visitantes": len(visitantes), "promedio_visitantes": round(len(visitantes) / dias, 1),
        "con_sesion_pct": round(100 * con_sesion / vistas_total) if vistas_total else 0,
        "dispositivos": _barras(sin_bots, etiquetas=DISPOSITIVOS), "bots": por_disp.get("bot", 0),
        "visitantes_disp": _barras(Counter(v.dispositivo for v in visitantes), etiquetas=DISPOSITIVOS),
        "sistemas": _barras(Counter(v.sistema for v in visitantes)),
        "navegadores": _barras(Counter(v.navegador for v in visitantes)),
        "rutas": rutas, "errores": errores_por_ruta(errores), "total_errores": sum(errores.values()),
        "sondeos": sondeos,
        "hay_datos": bool(filas),
    }


def datos_comunidad(db, dias: int) -> dict:
    hoy = date.today()
    desde_dt = datetime.combine(hoy - timedelta(days=dias - 1), datetime.min.time())

    def contar(modelo, *filtros):
        return db.query(func.count(modelo.id)).filter(*filtros).scalar() or 0

    perfiles = db.query(Perfil.usuario_id, Perfil.tipo, Perfil.en_memoria, Perfil.especie, Perfil.categoria,
                        Perfil.verificada, Perfil.verificacion, Perfil.oficial).all()
    mascotas = [p for p in perfiles if p.tipo == "mascota"]
    negocios = [p for p in perfiles if p.tipo == "entidad" and not p.oficial]
    con_mascota = {p.usuario_id for p in mascotas if not p.en_memoria}
    con_negocio = {p.usuario_id for p in negocios}
    cuentas = db.query(Usuario.id, Usuario.correo_verificado, Usuario.creado, Usuario.email).all()
    reales = [c for c in cuentas if not (c.email or "").endswith("@pawibook.demo")]
    ids = {c.id for c in reales}
    sociales = dict(db.query(CuentaSocial.proveedor, func.count(func.distinct(CuentaSocial.usuario_id)))
                    .group_by(CuentaSocial.proveedor).all())
    registros = Counter(c.creado.date() for c in reales if c.creado and c.creado >= desde_dt)
    serie = [{"fecha": hoy - timedelta(days=dias - 1 - i),
              "n": registros.get(hoy - timedelta(days=dias - 1 - i), 0)} for i in range(dias)]
    resenas = db.query(func.count(Resena.id), func.avg(Resena.estrellas)).one()
    agendas = [a for a in db.query(AgendaCitas).filter(AgendaCitas.activa.is_(True))]
    return {
        "cuentas": len(reales),
        "confirmadas": sum(1 for c in reales if c.correo_verificado),
        "nuevas": sum(registros.values()),
        "serie_registros": serie, "tope_registros": max([s["n"] for s in serie] + [1]),
        "tipos_cuenta": _barras(Counter(
            "Con mascotas y negocio" if c.id in con_mascota and c.id in con_negocio else
            "Solo mascotas" if c.id in con_mascota else "Solo negocio" if c.id in con_negocio else
            "Sin perfil todavía" for c in reales)),
        "acceso": _barras({"Correo y contraseña": len(ids) - sum(sociales.values()),
                           **{p.capitalize(): n for p, n in sociales.items()}}),
        "mascotas": sum(1 for p in mascotas if not p.en_memoria),
        "en_memoria": sum(1 for p in mascotas if p.en_memoria),
        "especies": _barras(Counter(cat.ESPECIES.get(p.especie or "otro", ("Otro",))[0]
                                    for p in mascotas if not p.en_memoria)),
        "negocios": len(negocios),
        "verificados": sum(1 for p in negocios if p.verificada),
        "por_verificar": sum(1 for p in negocios if p.verificacion == "pendiente"),
        "categorias": _barras(Counter(cat.CATEGORIAS_ENTIDAD.get(p.categoria or "otro", ("Otro",))[0]
                                      for p in negocios)),
        "con_citas": len(agendas),
        "actividad": [
            ("Publicaciones", contar(Publicacion, Publicacion.creado >= desde_dt), contar(Publicacion)),
            ("Comentarios", contar(Comentario, Comentario.creado >= desde_dt), contar(Comentario)),
            ("Me gusta", contar(MeGusta, MeGusta.creado >= desde_dt), contar(MeGusta)),
            ("Historias", contar(Historia, Historia.creado >= desde_dt), None),
            ("Seguimientos", contar(Seguimiento, Seguimiento.creado >= desde_dt), contar(Seguimiento)),
            ("Citas pedidas", contar(Cita, Cita.creado >= desde_dt), contar(Cita)),
            ("Calificaciones", contar(Resena, Resena.creado >= desde_dt), resenas[0] or 0),
            ("Solicitudes de adopción", contar(SolicitudAdopcion, SolicitudAdopcion.creado >= desde_dt),
             contar(SolicitudAdopcion)),
            ("Avisos de perdidos", contar(ReportePerdido, ReportePerdido.creado >= desde_dt), contar(ReportePerdido)),
        ],
        "estrellas": round(float(resenas[1]), 1) if resenas[1] else None,
        "en_adopcion": contar(MascotaAdopcion, MascotaAdopcion.estado.in_(("disponible", "reservado"))),
        "adoptadas": contar(MascotaAdopcion, MascotaAdopcion.estado == "adoptado"),
        "perdidos_activos": contar(ReportePerdido, ReportePerdido.estado == "activo"),
        "reunidos": contar(ReportePerdido, ReportePerdido.estado == "resuelto"),
        "citas_pendientes": contar(Cita, Cita.estado == "pendiente", Cita.fecha >= hoy),
        "citas_confirmadas": contar(Cita, Cita.estado == "confirmada", Cita.fecha >= hoy),
    }


@router.get("/superadmin", response_class=HTMLResponse)
def panel(request: Request, dias: int = 30):
    db = m.obtener_db(request)
    u = m.usuario_sesion(request, db)
    if not es_superadmin(u):
        raise HTTPException(404)  # para los demás, esta página no existe
    dias = dias if dias in PERIODOS else 30
    guardar()  # lo del último minuto también
    seguridad.registrar("superadmin_panel", request, usuario=u.id)
    return m.sin_cache(m.render(request, db, "superadmin.html", u, m.perfil_activo(u, db), periodos=PERIODOS,
                                v=datos_visitas(db, dias), c=datos_comunidad(db, dias), pawi=datos_pawi(db, dias), dias=dias,
                                retencion=RETENCION_DIAS))
