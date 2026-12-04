"""Notificaciones push del navegador (Web Push), como las de WhatsApp Web o Facebook: llegan aunque Pawibook no esté
abierto (en la computadora, con el navegador abierto; en Android, siempre; en iPhone, si Pawibook está instalado en
la pantalla de inicio).

- La persona las activa con un botón (`[data-push]` en pawibook.js): el navegador pide permiso, crea la suscripción
  con la clave pública VAPID y la manda a /api/push/suscribir. Se guarda en `SuscripcionPush` con el portal desde
  el que se activó (Pawibook y Pawibook Negocios son direcciones distintas: cada una tiene su suscripción).
- main.notificar() llama a avisar_notificacion(): las notificaciones de una mascota van a las suscripciones de
  «personas» de sus dueños (quien la administra y los invitados); las de un negocio, a las de «negocios» de su
  dueño. El chat de la familia avisa a los demás dueños (familia.py).
- El envío corre en un hilo aparte (no frena la página). Si el servicio del navegador responde 404/410, la
  suscripción ya no existe y se borra. El contenido va cifrado de punta a punta (lo exige Web Push).
- /sw.js (service worker: muestra el aviso y abre la página al tocarlo) y /manifest.webmanifest (para instalar
  Pawibook como app) se sirven en la raíz de cada portal.

Claves en .env / Azure: PAWIBOOK_VAPID_PUBLICA y PAWIBOOK_VAPID_PRIVADA (secreta). Sin ellas, todo esto se apaga.
"""
import json
import os
import re
import threading
import time
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

import correos
import seguridad
from models import DuenoMascota, Perfil, SessionLocal, SuscripcionPush, Usuario

router = APIRouter()
m = None  # módulo principal (main.py); lo fija instalar()

MAX_POR_CUENTA = 10  # navegadores por cuenta y portal
INTERVALO_REVISION = 15 * 60  # cada cuánto se revisan los recordatorios del calendario de quienes activaron avisos
HORAS_REVISION = range(8, 22)  # solo de 8:00 a 21:59 (hora de Lima): nadie recibe un recordatorio de madrugada


def instalar(app, modulo_principal):
    global m
    m = modulo_principal
    app.include_router(router)
    app.router.on_startup.append(iniciar_revision)


def clave_publica() -> str:
    return os.getenv("PAWIBOOK_VAPID_PUBLICA", "").strip()


def disponible() -> bool:
    return bool(clave_publica() and os.getenv("PAWIBOOK_VAPID_PRIVADA", "").strip())


# =================================================================== service worker y manifiesto

SERVICE_WORKER = """/* Pawibook: notificaciones push (push.py). Muestra el aviso y, al tocarlo, abre la página. */
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { cuerpo: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.titulo || "Pawibook", {
    body: d.cuerpo || "", icon: "/static/img/icono-192.png", badge: "/static/img/icono-192.png",
    tag: d.etiqueta || undefined, renotify: !!d.etiqueta, data: { url: d.url || "/" },
  }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/", self.location.origin).href;
  e.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then((ventanas) => {
    for (const v of ventanas) {
      if (new URL(v.url).origin === new URL(url).origin && "focus" in v) { v.navigate(url); return v.focus(); }
    }
    return clients.openWindow(url);
  }));
});
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
"""


@router.get("/sw.js", include_in_schema=False)
def service_worker():
    return Response(SERVICE_WORKER, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/manifest.webmanifest", include_in_schema=False)
def manifiesto(request: Request):
    negocios = m.portales.en_negocios(request)
    datos = {
        "name": "Pawibook Negocios" if negocios else "Pawibook",
        "short_name": "Negocios" if negocios else "Pawibook",
        "description": ("Tu veterinaria, tienda, refugio o restaurante en Pawibook" if negocios
                        else "La red social de tu mascota"),
        "start_url": "/", "scope": "/", "display": "standalone", "lang": "es",
        "background_color": "#F8F5EC", "theme_color": "#172B53" if negocios else "#013A6F",
        "icons": [{"src": "/static/img/icono-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/static/img/icono-512.png", "sizes": "512x512", "type": "image/png"},
                  {"src": "/static/img/icono-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
    }
    return JSONResponse(datos, media_type="application/manifest+json")


# =================================================================== suscribirse

@router.post("/api/push/suscribir")
async def suscribir(request: Request):
    db = m.obtener_db(request)
    u = m.usuario_sesion(request, db)
    if not u:
        raise HTTPException(401, "Inicia sesión para activar las notificaciones.")
    if not disponible():
        raise HTTPException(404)
    seguridad.limitar(request, "push", f"u{u.id}", 20, 3600)
    try:
        datos = await request.json()
        endpoint = str(datos["endpoint"])[:1000]
        p256dh, auth = str(datos["keys"]["p256dh"])[:200], str(datos["keys"]["auth"])[:100]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "Suscripción inválida.")
    if not endpoint.startswith("https://"):
        raise HTTPException(400, "Suscripción inválida.")
    portal = "negocios" if m.portales.en_negocios(request) else "personas"
    s = db.query(SuscripcionPush).filter(SuscripcionPush.endpoint == endpoint).first()
    nueva = s is None or s.usuario_id != u.id or s.portal != portal
    if s is None:
        cuantas = db.query(SuscripcionPush).filter(SuscripcionPush.usuario_id == u.id,
                                                   SuscripcionPush.portal == portal).order_by(SuscripcionPush.id).all()
        for vieja in cuantas[:max(0, len(cuantas) - MAX_POR_CUENTA + 1)]:
            db.delete(vieja)
        s = SuscripcionPush(endpoint=endpoint)
        db.add(s)
    s.usuario_id, s.portal, s.p256dh, s.auth = u.id, portal, p256dh, auth
    db.commit()
    request.session["push_id"] = s.id  # al cerrar sesión se borra (otra persona puede usar el mismo navegador)
    if nueva:  # cada página vuelve a mandar la suscripción ya activa: solo se anota la primera vez
        seguridad.registrar("push_activado", request, usuario=u.id, portal=portal,
                            equipo=_equipo(request.headers.get("user-agent", "")))
    return {"ok": True}


def _equipo(ua: str) -> str:
    import metricas
    return f"{metricas.dispositivo_de(ua)}/{metricas.sistema_de(ua)}/{metricas.navegador_de(ua)}"


def _limpio(valor, largo: int) -> str:
    """Texto del navegador para el registro: una sola línea, sin símbolos raros."""
    return re.sub(r"[^\w .,:;()'/-]", "", str(valor or ""))[:largo]


@router.post("/api/push/error")
async def error_navegador(request: Request):
    """El navegador cuenta por qué no pudo activar las notificaciones (etapa y tipo de error, nada personal): así
    se ve en el registro qué celulares o navegadores fallan y en qué paso."""
    db = m.obtener_db(request)
    u = m.usuario_sesion(request, db)
    if not u:
        raise HTTPException(401)
    seguridad.limitar(request, "push_error", f"u{u.id}", 20, 3600)
    try:
        datos = await request.json()
        datos = datos if isinstance(datos, dict) else {}
    except ValueError:
        datos = {}
    seguridad.registrar("push_fallo", request, usuario=u.id, etapa=_limpio(datos.get("etapa"), 20),
                        error=_limpio(datos.get("error"), 40), mensaje=_limpio(datos.get("mensaje"), 120),
                        equipo=_equipo(request.headers.get("user-agent", "")))
    return {"ok": True}


@router.post("/api/push/desuscribir")
async def desuscribir(request: Request):
    db = m.obtener_db(request)
    u = m.usuario_sesion(request, db)
    if not u:
        raise HTTPException(401)
    try:
        endpoint = str((await request.json())["endpoint"])[:1000]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400)
    db.query(SuscripcionPush).filter(SuscripcionPush.endpoint == endpoint,
                                     SuscripcionPush.usuario_id == u.id).delete()
    db.commit()
    request.session.pop("push_id", None)
    return {"ok": True}


def olvidar_al_salir(request: Request, db, u):
    """Al cerrar sesión: este navegador deja de recibir los avisos de esa cuenta."""
    sid = request.session.get("push_id")
    if sid and u:
        db.query(SuscripcionPush).filter(SuscripcionPush.id == sid, SuscripcionPush.usuario_id == u.id).delete()
        db.commit()


# =================================================================== enviar

def _url(enlace: str) -> str:
    """Dirección completa del aviso. El enlace decide el portal: los de Negocios se guardan como /business/...;
    el resto (p. ej. «le gusta tu publicación» de un negocio, que se ve en su perfil público) abre Pawibook."""
    enlace = enlace or "/"
    prefijo = m.portales.PREFIJO
    if enlace == prefijo or enlace.startswith(prefijo + "/"):
        return m.url_publica_negocios() + (enlace[len(prefijo):] or "/")
    return m.url_publica() + enlace


def _entregar(destinos: list, datos: dict):
    """Manda el aviso a cada navegador (en un hilo aparte). Borra las suscripciones que ya no existen."""
    from pywebpush import WebPushException, webpush
    muertas = []
    for sid, endpoint, p256dh, auth in destinos:
        try:
            webpush({"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}, json.dumps(datos),
                    vapid_private_key=os.getenv("PAWIBOOK_VAPID_PRIVADA", "").strip(),
                    vapid_claims={"sub": f"mailto:{correos.CORREO_PAWIBOOK}"}, ttl=86400, timeout=10)
        except WebPushException as e:
            codigo = getattr(getattr(e, "response", None), "status_code", None)
            if codigo in (404, 410):
                muertas.append(sid)
            else:
                seguridad.registrar("push_error", codigo=codigo)
        except Exception as e:  # noqa: BLE001 (un navegador que falla no frena a los demás)
            seguridad.registrar("push_error", error=type(e).__name__)
    if muertas:
        with SessionLocal() as db:
            db.query(SuscripcionPush).filter(SuscripcionPush.id.in_(muertas)).delete(synchronize_session=False)
            db.commit()


def avisar(db, usuario_ids, portal: str, titulo: str, cuerpo: str, enlace: str, etiqueta: Optional[str] = None):
    """Aviso push a todos los navegadores de esas cuentas en ese portal (sin esperar)."""
    usuario_ids = {i for i in usuario_ids if i}
    if not disponible() or not usuario_ids:
        return
    destinos = [(s.id, s.endpoint, s.p256dh, s.auth) for s in db.query(SuscripcionPush).filter(
        SuscripcionPush.usuario_id.in_(usuario_ids), SuscripcionPush.portal == portal)]
    if not destinos:
        return
    datos = {"titulo": titulo[:80], "cuerpo": cuerpo[:240], "url": _url(enlace), "etiqueta": etiqueta}
    threading.Thread(target=_entregar, args=(destinos, datos), daemon=True).start()


# =================================================================== recordatorios sin abrir Pawibook

def revisar_recordatorios():
    """Alertas del calendario y cumpleaños de las cuentas con avisos activos en Pawibook (sin esto, solo se crean
    cuando la persona navega). Duplicados no: Evento.alerta_enviada y Notificacion.clave."""
    with SessionLocal() as db:
        ids = [i for (i,) in db.query(SuscripcionPush.usuario_id)
               .filter(SuscripcionPush.portal == "personas").distinct()]
        for uid in ids:
            u = db.get(Usuario, uid)
            if not u or not u.correo_verificado:
                continue
            try:
                m.crear_recordatorios(db, u)
            except Exception as e:  # noqa: BLE001 (una cuenta con un problema no frena a las demás)
                db.rollback()
                seguridad.registrar("push_error", usuario=uid, error=type(e).__name__)


def _bucle_revision():
    while True:
        time.sleep(INTERVALO_REVISION)
        if disponible() and datetime.now().hour in HORAS_REVISION:
            try:
                revisar_recordatorios()
            except Exception as e:  # noqa: BLE001
                seguridad.registrar("push_error", error=type(e).__name__)


def iniciar_revision():
    if disponible() and os.getenv("PAWIBOOK_PUSH_REVISION", "1") != "0":
        threading.Thread(target=_bucle_revision, daemon=True, name="push-recordatorios").start()


def duenos_de(db, perfil: Perfil) -> set:
    ids = {perfil.usuario_id}
    if perfil.es_mascota:
        ids |= {u for (u,) in db.query(DuenoMascota.usuario_id).filter(DuenoMascota.perfil_id == perfil.id)}
    return ids


def avisar_notificacion(db, perfil_id: int, texto: str, enlace: Optional[str], actor_id: Optional[int]):
    """Push de una notificación de Pawibook (la llama main.notificar)."""
    if not disponible():
        return
    perfil = db.get(Perfil, perfil_id)
    if not perfil:
        return
    destino = duenos_de(db, perfil)
    if actor_id:  # quien hizo la acción no recibe su propio aviso (p. ej. otro dueño de la misma mascota)
        actor = db.get(Perfil, actor_id)
        if actor:
            destino -= duenos_de(db, actor)
    portal = "negocios" if perfil.es_entidad else "personas"
    avisar(db, destino, portal, perfil.nombre if perfil.es_mascota else f"{perfil.nombre} · Negocios", texto,
           enlace or ("/" if portal == "personas" else m.portales.PREFIJO + "/"))


# =================================================================== generar las claves (una sola vez)

def generar_claves() -> tuple:
    """Par de claves VAPID nuevo (base64url): (pública, privada). Cambiarlas anula las suscripciones guardadas."""
    import base64
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    clave = ec.generate_private_key(ec.SECP256R1())
    publica = clave.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64(publica), b64(clave.private_numbers().private_value.to_bytes(32, "big"))


if __name__ == "__main__":  # python push.py → líneas para pegar en .env (la privada es secreta: no la subas)
    pub, priv = generar_claves()
    print(f"PAWIBOOK_VAPID_PUBLICA={pub}\nPAWIBOOK_VAPID_PRIVADA={priv}")
