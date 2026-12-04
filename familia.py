"""Mascotas con varios dueños: quien creó el perfil (lo administra) invita a otras cuentas con un enlace de un solo
uso (para mandarlo por WhatsApp) o por correo. Los otros dueños pueden usar la mascota, editar su perfil y
manejar su calendario; solo quien la creó invita o quita a otros, la elimina o la marca en memoria.
Cada mascota con varios dueños tiene su página privada de familia: integrantes, chat y notas compartidas.

/p/{handle}/familia            página de la familia (solo sus dueños; para los demás, 404)
/familia/unirse?token=...      aceptar una invitación
/api/familia/{id}/mensajes     mensajes nuevos del chat (JSON), para actualizarlo sin recargar
"""
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import and_, func
from sqlalchemy.orm import selectinload

import correos
import seguridad
from models import (
    DuenoMascota, InvitacionMascota, LecturaFamilia, MensajeFamilia, NotaMascota, Perfil, Usuario,
)
from utilidades import fecha_corta

router = APIRouter()
m = None  # módulo principal (main.py); lo fija instalar()

DIAS_INVITACION = 7
MAX_DUENOS = 10            # otros dueños por mascota
MAX_INVITACIONES = 20      # pendientes por mascota
LIMITE_INVITAR_HORA = 10   # invitaciones por cuenta
LIMITE_MENSAJES_MINUTO = 30
MAX_MENSAJES = 150         # los que se muestran en el chat


def instalar(app, modulo_principal):
    global m
    m = modulo_principal
    app.include_router(router)


# =================================================================== ayudas

def huella(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def mascota_de_mi_familia(db, handle: str, u: Usuario) -> Perfil:
    pf = db.query(Perfil).filter(Perfil.handle == handle).first()
    if not pf or not pf.es_mascota or not u.es_dueno(pf):
        raise HTTPException(404)  # la página de la familia solo existe para sus dueños
    return pf


def integrantes(db, pf: Perfil) -> list:
    """[(usuario, administra)]: primero quien creó el perfil."""
    otros = (db.query(DuenoMascota).options(selectinload(DuenoMascota.usuario))
             .filter(DuenoMascota.perfil_id == pf.id).order_by(DuenoMascota.id).all())
    return [(pf.usuario, True)] + [(d.usuario, False) for d in otros if d.usuario_id != pf.usuario_id]


def sin_leer(db, u: Optional[Usuario]) -> dict:
    """{mascota_id: mensajes sin leer} en los chats de las mascotas que la cuenta comparte con otros dueños."""
    if not u:
        return {}
    ids = [x.id for x in u.mis_perfiles if x.es_mascota]
    if not ids:
        return {}
    filas = (db.query(MensajeFamilia.perfil_id, func.count(MensajeFamilia.id))
             .outerjoin(LecturaFamilia, and_(LecturaFamilia.perfil_id == MensajeFamilia.perfil_id,
                                             LecturaFamilia.usuario_id == u.id))
             .filter(MensajeFamilia.perfil_id.in_(ids), MensajeFamilia.usuario_id != u.id,
                     MensajeFamilia.id > func.coalesce(LecturaFamilia.ultimo_id, 0))
             .group_by(MensajeFamilia.perfil_id).all())
    return {pid: n for pid, n in filas if n}


def marcar_leidos(db, pf: Perfil, u: Usuario):
    ultimo = db.query(func.max(MensajeFamilia.id)).filter(MensajeFamilia.perfil_id == pf.id).scalar() or 0
    lectura = db.query(LecturaFamilia).filter(LecturaFamilia.perfil_id == pf.id,
                                              LecturaFamilia.usuario_id == u.id).first()
    if lectura is None:
        db.add(LecturaFamilia(perfil_id=pf.id, usuario_id=u.id, ultimo_id=ultimo))
    elif lectura.ultimo_id < ultimo:
        lectura.ultimo_id = ultimo
    db.commit()


def mensaje_a_datos(x: MensajeFamilia, u: Usuario) -> dict:
    return {"id": x.id, "autor": x.usuario.nombre.split()[0] if x.usuario else "", "mio": x.usuario_id == u.id,
            "texto": x.texto, "cuando": x.creado.strftime("%d/%m %H:%M") if x.creado else ""}


def transferir_al_borrar(db, u: Usuario) -> list:
    """Al eliminar su cuenta quien creó una mascota con otros dueños, la mascota pasa al dueño más antiguo (que
    la administra desde entonces) en vez de borrarse. Devuelve las mascotas que pasaron."""
    pasaron = []
    for pf in [x for x in u.perfiles if x.es_mascota]:
        otro = (db.query(DuenoMascota).filter(DuenoMascota.perfil_id == pf.id, DuenoMascota.usuario_id != u.id)
                .order_by(DuenoMascota.id).first())
        if not otro:
            continue
        pf.usuario = db.get(Usuario, otro.usuario_id)  # sale de las mascotas de esta cuenta (no se borra)
        db.delete(otro)
        db.flush()
        m.notificar(db, pf.id, "familia", f"Ahora administras el perfil de {pf.nombre}: la cuenta que lo creó "
                                          "se eliminó.", f"/p/{pf.handle}/familia", clave=f"familia-admin:{pf.id}:{otro.usuario_id}")
        pasaron.append(pf.id)
    db.commit()
    return pasaron


# =================================================================== página de la familia

@router.get("/p/{handle}/familia", response_class=HTMLResponse)
def pagina(request: Request, handle: str):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = mascota_de_mi_familia(db, handle, u)
    administra = pf.usuario_id == u.id
    mensajes = (db.query(MensajeFamilia).options(selectinload(MensajeFamilia.usuario))
                .filter(MensajeFamilia.perfil_id == pf.id).order_by(MensajeFamilia.id.desc()).limit(MAX_MENSAJES).all())
    mensajes.reverse()
    notas = (db.query(NotaMascota).options(selectinload(NotaMascota.usuario)).filter(NotaMascota.perfil_id == pf.id)
             .order_by(NotaMascota.fijada.desc(), NotaMascota.id.desc()).all())
    pendientes = []
    if administra:
        pendientes = (db.query(InvitacionMascota).filter(InvitacionMascota.perfil_id == pf.id,
                                                         InvitacionMascota.usada.is_(None),
                                                         InvitacionMascota.expira > datetime.now())
                      .order_by(InvitacionMascota.id.desc()).all())
    marcar_leidos(db, pf, u)
    enlace = request.session.pop("enlace_familia", None)  # el enlace recién creado se ve una sola vez
    return m.sin_cache(m.render(
        request, db, "familia.html", u, m.perfil_activo(u, db), pf=pf, administra=administra,
        integrantes=integrantes(db, pf), mensajes=[mensaje_a_datos(x, u) for x in mensajes], notas=notas,
        pendientes=pendientes, enlace_nuevo=enlace if enlace and enlace.get("pf") == pf.id else None,
        dias_invitacion=DIAS_INVITACION, max_duenos=MAX_DUENOS, fecha_corta=fecha_corta), True)


def solo_admin(db, request, handle) -> tuple:
    u = m.requiere_usuario(request, db)
    pf = mascota_de_mi_familia(db, handle, u)
    if pf.usuario_id != u.id:
        raise HTTPException(403)
    return u, pf


def puede_invitar(db, request, u, pf) -> Optional[str]:
    otros = db.query(func.count(DuenoMascota.id)).filter(DuenoMascota.perfil_id == pf.id).scalar()
    if otros >= MAX_DUENOS:
        return f"{pf.nombre} ya tiene {MAX_DUENOS} dueños además de ti."
    vivas = db.query(func.count(InvitacionMascota.id)).filter(
        InvitacionMascota.perfil_id == pf.id, InvitacionMascota.usada.is_(None),
        InvitacionMascota.expira > datetime.now()).scalar()
    if vivas >= MAX_INVITACIONES:
        return "Tienes muchas invitaciones sin usar: anula alguna antes de crear otra."
    if m.intentos_agotados(request, ("familia_invitar", f"u{u.id}", LIMITE_INVITAR_HORA, 3600)):
        return "Creaste muchas invitaciones en poco tiempo. Inténtalo más tarde."
    return None


def nueva_invitacion(db, u, pf, email=None) -> str:
    token = secrets.token_urlsafe(24)
    db.add(InvitacionMascota(perfil_id=pf.id, creada_por=u.id, token_hash=huella(token), email=email,
                             expira=datetime.now() + timedelta(days=DIAS_INVITACION)))
    db.commit()
    return f"{m.url_publica()}/familia/unirse?token={token}"


@router.post("/p/{handle}/familia/enlace")
def crear_enlace(request: Request, handle: str):
    db = m.obtener_db(request)
    u, pf = solo_admin(db, request, handle)
    error = puede_invitar(db, request, u, pf)
    if error:
        m.flash(request, error, "error")
    else:
        request.session["enlace_familia"] = {"pf": pf.id, "url": nueva_invitacion(db, u, pf)}
        seguridad.registrar("familia_invitacion", request, usuario=u.id, perfil=pf.id, tipo="enlace")
    return RedirectResponse(f"/p/{pf.handle}/familia#invitar", 303)


@router.post("/p/{handle}/familia/correo")
async def invitar_por_correo(request: Request, handle: str):
    db = m.obtener_db(request)
    u, pf = solo_admin(db, request, handle)
    email = ((await request.form()).get("email") or "").strip().lower()[:200]
    volver = RedirectResponse(f"/p/{pf.handle}/familia#invitar", 303)
    if seguridad.error_correo(email) or email == u.email.lower():
        m.flash(request, "Escribe el correo de la otra persona.", "error")
        return volver
    error = puede_invitar(db, request, u, pf)
    if error:
        m.flash(request, error, "error")
        return volver
    enlace = nueva_invitacion(db, u, pf, email=email)
    correos.enviar_en_segundo_plano(email, *correos.correo_invitacion_familia(
        u.nombre.split()[0], pf.nombre, enlace, DIAS_INVITACION, m.url_publica()))
    seguridad.registrar("familia_invitacion", request, usuario=u.id, perfil=pf.id, tipo="correo")
    # Igual exista o no una cuenta con ese correo: no se revela quién usa Pawibook
    m.flash(request, f"Listo: enviamos la invitación a {email}. Vence en {DIAS_INVITACION} días.")
    return volver


@router.post("/p/{handle}/familia/invitacion/{iid}/anular")
def anular_invitacion(request: Request, handle: str, iid: int):
    db = m.obtener_db(request)
    u, pf = solo_admin(db, request, handle)
    inv = db.get(InvitacionMascota, iid)
    if inv and inv.perfil_id == pf.id and not inv.usada:
        db.delete(inv)
        db.commit()
        m.flash(request, "Invitación anulada: el enlace ya no sirve.")
    return RedirectResponse(f"/p/{pf.handle}/familia#invitar", 303)


@router.post("/p/{handle}/familia/quitar/{uid}")
def quitar(request: Request, handle: str, uid: int):
    db = m.obtener_db(request)
    u, pf = solo_admin(db, request, handle)
    d = db.query(DuenoMascota).filter(DuenoMascota.perfil_id == pf.id, DuenoMascota.usuario_id == uid).first()
    if d:
        nombre = d.usuario.nombre.split()[0]
        if d.usuario.perfil_activo_id == pf.id:
            d.usuario.perfil_activo_id = None
        db.delete(d)
        db.commit()
        seguridad.registrar("familia_quitado", request, usuario=u.id, perfil=pf.id, quitado=uid)
        m.flash(request, f"{nombre} ya no es dueño de {pf.nombre}.")
    return RedirectResponse(f"/p/{pf.handle}/familia", 303)


@router.post("/p/{handle}/familia/salir")
def salir(request: Request, handle: str):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = mascota_de_mi_familia(db, handle, u)
    if pf.usuario_id == u.id:
        m.flash(request, "Administras este perfil: no puedes salir de su familia (puedes eliminarlo).", "error")
        return RedirectResponse(f"/p/{pf.handle}/familia", 303)
    db.query(DuenoMascota).filter(DuenoMascota.perfil_id == pf.id, DuenoMascota.usuario_id == u.id).delete()
    if u.perfil_activo_id == pf.id:
        u.perfil_activo_id = None
    db.commit()
    m.flash(request, f"Saliste de la familia de {pf.nombre}.")
    return RedirectResponse("/mis-perfiles", 303)


# =================================================================== unirse con una invitación

def invitacion_vigente(db, token: str) -> Optional[InvitacionMascota]:
    if not token:
        return None
    inv = db.query(InvitacionMascota).filter(InvitacionMascota.token_hash == huella(token)).first()
    if not inv or inv.usada or inv.expira < datetime.now():
        return None
    return inv


@router.get("/familia/unirse", response_class=HTMLResponse)
def ver_invitacion(request: Request, token: str = ""):
    db = m.obtener_db(request)
    u = m.usuario_sesion(request, db)
    inv = invitacion_vigente(db, token)
    pf = db.get(Perfil, inv.perfil_id) if inv else None
    error = None
    if not inv or not pf or not pf.presente:
        error = "Esta invitación ya no sirve: venció, ya se usó o la anularon. Pide un enlace nuevo."
    elif u and inv.email and inv.email != u.email.lower():
        error = "Esta invitación se envió a otro correo. Entra con la cuenta de ese correo para aceptarla."
    respuesta = m.render(request, db, "familia_unirse.html", u, m.perfil_activo(u, db) if u else None, inv=inv,
                         pf=pf if not error else None, error=error, token=token,
                         ya_es_dueno=bool(u and pf and u.es_dueno(pf)),
                         siguiente=quote(f"/familia/unirse?token={token}", safe=""))
    return m.sin_cache(respuesta, True)


@router.post("/familia/unirse")
async def aceptar(request: Request):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    token = ((await request.form()).get("token") or "")[:100]
    inv = invitacion_vigente(db, token)
    pf = db.get(Perfil, inv.perfil_id) if inv else None
    if not inv or not pf or not pf.presente or (inv.email and inv.email != u.email.lower()):
        m.flash(request, "Esta invitación ya no sirve. Pide un enlace nuevo.", "error")
        return RedirectResponse("/", 303)
    if not u.es_dueno(pf):
        db.add(DuenoMascota(perfil_id=pf.id, usuario_id=u.id))
        if not m.perfil_activo(u, db):
            u.perfil_activo_id = pf.id
    inv.usada = datetime.now()
    m.notificar(db, pf.id, "familia", f"{u.nombre.split()[0]} ahora también es dueño de {pf.nombre} 🐾",
                f"/p/{pf.handle}/familia", clave=f"familia:{pf.id}:{u.id}")
    db.commit()
    seguridad.registrar("familia_unido", request, usuario=u.id, perfil=pf.id)
    m.flash(request, f"¡Listo! Ahora también eres parte de la familia de {pf.nombre}. 🐾")
    return RedirectResponse(f"/p/{pf.handle}/familia", 303)


# =================================================================== chat y notas

@router.post("/p/{handle}/familia/mensaje")
async def enviar_mensaje(request: Request, handle: str):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = mascota_de_mi_familia(db, handle, u)
    texto = ((await request.form()).get("texto") or "").strip()[:1000]
    quiere_json = "application/json" in request.headers.get("accept", "")
    if not texto:
        return {"ok": False} if quiere_json else RedirectResponse(f"/p/{pf.handle}/familia#chat", 303)
    if m.intentos_agotados(request, ("familia_chat", f"u{u.id}", LIMITE_MENSAJES_MINUTO, 60)):
        if quiere_json:
            raise HTTPException(429, "Muchos mensajes seguidos: espera un momento.")
        m.flash(request, "Muchos mensajes seguidos: espera un momento.", "error")
        return RedirectResponse(f"/p/{pf.handle}/familia#chat", 303)
    x = MensajeFamilia(perfil_id=pf.id, usuario_id=u.id, texto=texto)
    db.add(x)
    db.commit()
    marcar_leidos(db, pf, u)
    import push  # aviso del navegador a los demás dueños (los mensajes seguidos se juntan en uno: etiqueta)
    push.avisar(db, push.duenos_de(db, pf) - {u.id}, "personas", f"{pf.nombre} · familia",
                f"{u.nombre.split()[0]}: {texto[:160]}", f"/p/{pf.handle}/familia#chat", etiqueta=f"familia-{pf.id}")
    if quiere_json:
        return {"ok": True, "mensaje": mensaje_a_datos(x, u)}
    return RedirectResponse(f"/p/{pf.handle}/familia#chat", 303)


@router.get("/api/familia/{pid}/mensajes")
def mensajes_nuevos(request: Request, pid: int, despues: int = 0):
    db = m.obtener_db(request)
    u = m.usuario_sesion(request, db)
    pf = db.get(Perfil, pid)
    if not u or not pf or not u.es_dueno(pf):
        raise HTTPException(404)
    nuevos = (db.query(MensajeFamilia).options(selectinload(MensajeFamilia.usuario))
              .filter(MensajeFamilia.perfil_id == pf.id, MensajeFamilia.id > despues)
              .order_by(MensajeFamilia.id).limit(MAX_MENSAJES).all())
    if nuevos:
        marcar_leidos(db, pf, u)
    return {"mensajes": [mensaje_a_datos(x, u) for x in nuevos]}


@router.post("/p/{handle}/familia/nota")
async def nueva_nota(request: Request, handle: str):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = mascota_de_mi_familia(db, handle, u)
    form = await request.form()
    texto = (form.get("texto") or "").strip()[:1000]
    if texto:
        if db.query(func.count(NotaMascota.id)).filter(NotaMascota.perfil_id == pf.id).scalar() >= 100:
            m.flash(request, "Ya hay 100 notas: borra alguna antes.", "error")
        else:
            db.add(NotaMascota(perfil_id=pf.id, usuario_id=u.id, texto=texto, fijada=form.get("fijada") == "1"))
            db.commit()
    return RedirectResponse(f"/p/{pf.handle}/familia#notas", 303)


def nota_de(db, request, handle, nid):
    u = m.requiere_usuario(request, db)
    pf = mascota_de_mi_familia(db, handle, u)
    n = db.get(NotaMascota, nid)
    if not n or n.perfil_id != pf.id:
        raise HTTPException(404)
    return u, pf, n


@router.post("/p/{handle}/familia/nota/{nid}/fijar")
def fijar_nota(request: Request, handle: str, nid: int):
    db = m.obtener_db(request)
    u, pf, n = nota_de(db, request, handle, nid)
    n.fijada = not n.fijada
    db.commit()
    return RedirectResponse(f"/p/{pf.handle}/familia#notas", 303)


@router.post("/p/{handle}/familia/nota/{nid}/eliminar")
def eliminar_nota(request: Request, handle: str, nid: int):
    db = m.obtener_db(request)
    u, pf, n = nota_de(db, request, handle, nid)
    if n.usuario_id != u.id and pf.usuario_id != u.id:
        raise HTTPException(403)  # la borra quien la escribió o quien administra la mascota
    db.delete(n)
    db.commit()
    return RedirectResponse(f"/p/{pf.handle}/familia#notas", 303)
