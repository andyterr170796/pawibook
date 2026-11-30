"""Pawibook Negocios: el portal de veterinarias, tiendas, refugios, restaurantes pet friendly y demás entidades.

Rutas internas bajo /negocios. En su propio host (negocios.pawibook.com, negocios.localhost) se ven sin el
prefijo: ver portales.py. Es la misma cuenta de Pawibook; el negocio con el que se trabaja va en la sesión
("negocio_id"), así no se mezcla con la mascota activa del portal de familias.
"""
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

import catalogos as cat
from models import Anuncio, Comentario, MeGusta, Notificacion, Perfil, Publicacion, Seguimiento, Usuario
from portales import rn
from utilidades import a_fecha, borrar_archivo, guardar_imagen, url_segura

router = APIRouter(prefix="/negocios")
m = None  # módulo principal (main.py); lo fija instalar() para no importarlo dos veces

DEMO_NEGOCIOS_EMAIL = "negocios@pawibook.demo"


def instalar(app, modulo_principal):
    global m
    m = modulo_principal
    app.include_router(router)


# =================================================================== ayudas

def mis_negocios(u: Usuario) -> list:
    return [x for x in u.perfiles if x.es_entidad]


def negocio_activo(request: Request, u: Usuario) -> Optional[Perfil]:
    negocios = mis_negocios(u)
    elegido = request.session.get("negocio_id")
    actual = next((x for x in negocios if x.id == elegido), None) or (negocios[0] if negocios else None)
    if actual and elegido != actual.id:
        request.session["negocio_id"] = actual.id
    return actual


def requiere_negocio(request: Request, db):
    u = m.requiere_usuario(request, db)
    n = negocio_activo(request, u)
    if not n:
        raise m.RedirigirA(rn(request, "/perfil/nuevo?bienvenida=1"))
    return u, n


def negocio_propio(u: Usuario, pid: int) -> Perfil:
    pf = next((x for x in mis_negocios(u) if x.id == pid), None)
    if not pf:
        raise HTTPException(404)
    return pf


def pagina(request: Request, db, plantilla: str, u=None, n=None, **ctx):
    return m.render(request, db, plantilla, u, None, negocio=n, **ctx)


def ir(request: Request, ruta: str = "/"):
    return RedirectResponse(rn(request, ruta), 303)


def vigente(a: Anuncio, hoy: date) -> bool:
    return (a.estado == "activo" and (a.fecha_inicio is None or a.fecha_inicio <= hoy)
            and (a.fecha_fin is None or a.fecha_fin >= hoy))


def pendientes_perfil(n: Perfil) -> list:
    """Lo que le falta al perfil para que las familias lo encuentren y confíen: (hecho, texto)."""
    items = [
        (bool(n.foto), "Foto o logo"),
        (bool(n.portada), "Foto de portada"),
        (len((n.descripcion or "").split()) >= 15, "Descripción de lo que ofreces"),
        (bool(n.direccion), "Dirección"),
        (bool(n.horario), "Horario de atención"),
        (bool(n.telefono or n.email_contacto), "Teléfono o correo de contacto"),
        (n.lat is not None and bool(n.mostrar_en_mapa), "Ubicación visible en el mapa"),
    ]
    if n.categoria == "restaurante":
        items.append((bool(n.lista_tags), "Lo que ofreces a las mascotas (terraza, agua, menú…)"))
    return items


# =================================================================== inicio y panel

@router.get("/", response_class=HTMLResponse)
def inicio(request: Request):
    db = m.obtener_db(request)
    u = m.usuario_sesion(request, db)
    n = negocio_activo(request, u) if u else None
    if not n:
        return pagina(request, db, "negocios/landing.html", u,
                      hay_demo=db.query(Usuario.id).filter(Usuario.email == DEMO_NEGOCIOS_EMAIL).first() is not None,
                      n_mascotas=db.query(func.count(Perfil.id)).filter(Perfil.tipo == "mascota").scalar(),
                      n_negocios=db.query(func.count(Perfil.id)).filter(Perfil.tipo == "entidad").scalar())

    hoy, hace_30 = date.today(), datetime.now() - timedelta(days=30)
    de_mis_posts = select(Publicacion.id).where(Publicacion.perfil_id == n.id)
    anuncios = db.query(Anuncio).filter(Anuncio.perfil_id == n.id).order_by(Anuncio.id.desc()).all()
    stats = {
        "seguidores": db.query(func.count(Seguimiento.id)).filter(Seguimiento.seguido_id == n.id).scalar(),
        "seguidores_30": db.query(func.count(Seguimiento.id)).filter(
            Seguimiento.seguido_id == n.id, Seguimiento.creado >= hace_30).scalar(),
        "publicaciones": db.query(func.count(Publicacion.id)).filter(Publicacion.perfil_id == n.id).scalar(),
        "me_gusta": db.query(func.count(MeGusta.id)).filter(MeGusta.publicacion_id.in_(de_mis_posts)).scalar(),
        "comentarios": db.query(func.count(Comentario.id)).filter(
            Comentario.publicacion_id.in_(de_mis_posts), Comentario.perfil_id != n.id).scalar(),
        "anuncios_activos": sum(1 for a in anuncios if vigente(a, hoy)),
        "anuncios_pendientes": sum(1 for a in anuncios if a.estado == "pendiente"),
        "impresiones": sum(a.impresiones or 0 for a in anuncios),
        "clics": sum(a.clics or 0 for a in anuncios),
    }
    avisos = (db.query(Notificacion).options(selectinload(Notificacion.actor))
              .filter(Notificacion.perfil_id == n.id).order_by(Notificacion.id.desc()).limit(8).all())
    nuevas = {x.id for x in avisos if not x.leida}
    if nuevas:
        db.query(Notificacion).filter(Notificacion.id.in_(nuevas)).update({"leida": True}, synchronize_session=False)
        db.commit()
    comentarios = (db.query(Comentario).options(selectinload(Comentario.autor))
                   .filter(Comentario.publicacion_id.in_(de_mis_posts), Comentario.perfil_id != n.id)
                   .order_by(Comentario.id.desc()).limit(5).all())
    return pagina(request, db, "negocios/panel.html", u, n, stats=stats, avisos=avisos, nuevas=nuevas,
                  comentarios=comentarios, pendientes=pendientes_perfil(n), anuncios=anuncios[:3])


@router.post("/activar/{pid}")
def activar(request: Request, pid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = negocio_propio(u, pid)
    request.session["negocio_id"] = pf.id
    m.flash(request, f"Ahora estás gestionando {pf.nombre}.")
    return RedirectResponse(m.volver(request, rn(request, "/")), 303)


# =================================================================== perfil del negocio

def _formulario(request, db, u, n, datos, nuevo, error=None, bienvenida=False):
    pid = datos.get("id")
    return pagina(request, db, "perfil_form.html", u, n, datos=datos, nuevo=nuevo, error=error, bienvenida=bienvenida,
                  layout="negocios/base.html",
                  accion_form=rn(request, "/perfil/nuevo" if nuevo else f"/perfil/{pid}/editar"),
                  accion_eliminar=rn(request, f"/perfil/{pid}/eliminar") if pid else None,
                  url_cancelar=rn(request, "/"))


@router.get("/perfil/nuevo", response_class=HTMLResponse)
def nuevo_negocio_form(request: Request, categoria: str = "", bienvenida: int = 0):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    return _formulario(request, db, u, negocio_activo(request, u), m.datos_vacios("entidad", categoria), True,
                       bienvenida=bool(bienvenida))


@router.post("/perfil/nuevo")
async def crear_negocio(request: Request):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    form = await request.form()
    pf = Perfil(usuario_id=u.id, tipo="entidad")
    error = await m.aplicar_formulario_perfil(db, pf, form, nuevo=True)
    if error:
        return _formulario(request, db, u, negocio_activo(request, u), m.datos_desde_form(form, "entidad"), True, error)
    db.add(pf)
    db.commit()
    request.session["negocio_id"] = pf.id
    m.flash(request, f"¡{pf.nombre} ya está en Pawibook! Completa tu perfil para que las familias te encuentren.")
    return ir(request, "/")


@router.get("/perfil", response_class=HTMLResponse)
def mi_negocio(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    return ir(request, f"/perfil/{n.id}/editar")


@router.get("/perfil/{pid}/editar", response_class=HTMLResponse)
def editar_negocio_form(request: Request, pid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = negocio_propio(u, pid)
    request.session["negocio_id"] = pf.id
    return _formulario(request, db, u, pf, m.perfil_a_datos(pf), False)


@router.post("/perfil/{pid}/editar")
async def editar_negocio(request: Request, pid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = negocio_propio(u, pid)
    form = await request.form()
    error = await m.aplicar_formulario_perfil(db, pf, form, nuevo=False)
    if error:
        db.rollback()
        datos = m.datos_desde_form(form, "entidad")
        datos.update({"id": pf.id, "foto": pf.foto, "portada": pf.portada})
        return _formulario(request, db, u, pf, datos, False, error)
    db.commit()
    m.flash(request, "Perfil del negocio actualizado.")
    return ir(request, "/")


@router.post("/perfil/{pid}/eliminar")
async def eliminar_negocio(request: Request, pid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = negocio_propio(u, pid)
    form = await request.form()
    if (form.get("confirmar") or "").strip().lower() != pf.nombre.strip().lower():
        m.flash(request, "Para eliminar escribe el nombre exacto del negocio.", "error")
        return ir(request, f"/perfil/{pid}/editar")
    nombre = pf.nombre
    m.borrar_perfil(db, u, pf)
    request.session.pop("negocio_id", None)
    m.flash(request, f"Se eliminó {nombre} de Pawibook.")
    return ir(request, "/")


# =================================================================== publicaciones

@router.get("/publicaciones", response_class=HTMLResponse)
def publicaciones(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    posts = (m.consulta_publicaciones(db).filter(Publicacion.perfil_id == n.id)
             .order_by(Publicacion.id.desc()).limit(50).all())
    m.preparar_publicaciones(db, posts, n)
    return pagina(request, db, "negocios/publicaciones.html", u, n, posts=posts)


@router.post("/publicar")
async def publicar(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    error = await m.crear_publicacion(db, n, await request.form())
    m.flash(request, error or f"Publicado como {n.nombre}. Tus seguidores lo verán en su inicio.",
            "error" if error else "ok")
    return ir(request, "/publicaciones")


@router.post("/publicacion/{pid}/eliminar")
def eliminar_publicacion(request: Request, pid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    post = db.get(Publicacion, pid)
    if not post or post.perfil_id not in {x.id for x in mis_negocios(u)}:
        raise HTTPException(404)
    borrar_archivo(post.imagen)
    db.delete(post)
    db.commit()
    m.flash(request, "Publicación eliminada.")
    return ir(request, "/publicaciones")


@router.post("/publicacion/{pid}/responder")
async def responder(request: Request, pid: int):
    """El negocio responde en sus propias publicaciones (a quienes le comentaron)."""
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    post = db.get(Publicacion, pid)
    autor = next((x for x in mis_negocios(u) if post and x.id == post.perfil_id), None)
    if not autor:
        raise HTTPException(404)
    texto = ((await request.form()).get("texto") or "").strip()[:1000]
    if not texto:
        m.flash(request, "Escribe una respuesta.", "error")
        return ir(request, "/publicaciones")
    c = Comentario(publicacion_id=pid, perfil_id=autor.id, texto=texto)
    db.add(c)
    db.flush()
    for pid_otro in {x.perfil_id for x in post.comentarios if x.perfil_id != autor.id}:
        m.notificar(db, pid_otro, "comentario", f"{autor.nombre} respondió: “{texto[:80]}”",
                    f"/p/{autor.handle}#post-{pid}", actor_id=autor.id, clave=f"respuesta:{c.id}:{pid_otro}")
    db.commit()
    m.flash(request, "Respuesta publicada.")
    return ir(request, f"/publicaciones#post-{pid}")


# =================================================================== anuncios

@router.get("/anuncios", response_class=HTMLResponse)
def anuncios(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    lista = db.query(Anuncio).filter(Anuncio.perfil_id == n.id).order_by(Anuncio.id.desc()).all()
    return pagina(request, db, "negocios/anuncios.html", u, n, anuncios=lista,
                  puede_gratis_todo=n.categoria in cat.ENTIDADES_ANUNCIO_GRATIS)


@router.post("/anuncios/nuevo")
async def crear_anuncio(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    form = await request.form()
    tipo = form.get("tipo") if form.get("tipo") in ("pagado", "gratuito") else "pagado"
    titulo = (form.get("titulo") or "").strip()[:120]
    texto = (form.get("texto") or "").strip()[:600]
    if not titulo:
        m.flash(request, "El anuncio necesita un título.", "error")
        return ir(request, "/anuncios")
    if tipo == "gratuito":
        categoria = form.get("categoria_gratuito")
        if categoria not in cat.CATEGORIAS_ANUNCIO_GRATUITO:
            categoria = "adopcion"
        if not (n.categoria in cat.ENTIDADES_ANUNCIO_GRATIS or categoria in cat.CAMPANAS_GRATIS_PARA_TODOS):
            m.flash(request, "Los anuncios gratuitos son para centros de adopción, caridades y campañas gratuitas "
                             "de vacunación o esterilización.", "error")
            return ir(request, "/anuncios")
        plan = None
    else:
        categoria = form.get("categoria_pagado")
        if categoria not in cat.CATEGORIAS_ANUNCIO_PAGADO:
            categoria = "promocion"
        plan = form.get("plan") if form.get("plan") in cat.PLANES_ANUNCIO else "semana"
    try:
        imagen = await guardar_imagen(form.get("imagen"), "anuncios", 1200)
    except ValueError as e:
        m.flash(request, str(e), "error")
        return ir(request, "/anuncios")
    fin = a_fecha(form.get("fecha_fin")) if tipo == "gratuito" else None
    db.add(Anuncio(perfil_id=n.id, tipo=tipo, categoria=categoria, titulo=titulo, texto=texto, imagen=imagen,
                   enlace=url_segura(form.get("enlace")), plan=plan, fecha_fin=fin, estado="pendiente"))
    db.commit()
    m.flash(request, "Anuncio enviado. Quedará visible cuando el equipo de Pawibook lo apruebe"
                     + (" y se confirme el pago." if tipo == "pagado" else "."))
    return ir(request, "/anuncios")


def _anuncio_propio(request: Request, db, aid: int):
    u = m.requiere_usuario(request, db)
    a = db.get(Anuncio, aid)
    if not a or a.perfil_id not in {x.id for x in mis_negocios(u)}:
        raise HTTPException(404)
    return a


@router.post("/anuncios/{aid}/pausar")
def pausar_anuncio(request: Request, aid: int):
    db = m.obtener_db(request)
    a = _anuncio_propio(request, db, aid)
    if a.estado == "activo":
        a.estado = "pausado"
    elif a.estado == "pausado":
        a.estado = "activo"
    db.commit()
    return ir(request, "/anuncios")


@router.post("/anuncios/{aid}/eliminar")
def eliminar_anuncio(request: Request, aid: int):
    db = m.obtener_db(request)
    a = _anuncio_propio(request, db, aid)
    borrar_archivo(a.imagen)
    db.delete(a)
    db.commit()
    m.flash(request, "Anuncio eliminado.")
    return ir(request, "/anuncios")
