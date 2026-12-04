"""Pawibook Negocios: el portal de veterinarias, tiendas, refugios, restaurantes pet friendly y demás entidades.

Rutas internas bajo /business. En su propio host (business.pawibook.com, business.localhost) se ven sin el
prefijo: ver portales.py. Es la misma cuenta de Pawibook; el negocio con el que se trabaja va en la sesión
("negocio_id"), así no se mezcla con la mascota activa del portal de familias.
"""
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

import catalogos as cat
import correos
import etiquetas
import seguridad
from models import (
    Anuncio, Cita, Comentario, Historia, MascotaAdopcion, MeGusta, Notificacion, Perfil, Producto, Publicacion,
    Seguimiento, SolicitudAdopcion, Usuario, VistaHistoria,
)
from portales import rn
from utilidades import (
    a_int, borrar_archivo, guardar_imagen, limpiar_precio, moneda_valida, nacimiento_desde_edad, normalizar,
    ruc_valido, url_segura,
)

router = APIRouter(prefix="/business")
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
    citas_por_confirmar = 0
    if n:  # el número junto a «Citas» en el menú
        citas_por_confirmar = db.query(func.count(Cita.id)).filter(
            Cita.negocio_id == n.id, Cita.estado == "pendiente", Cita.fecha >= date.today()).scalar()
    return m.render(request, db, plantilla, u, None, negocio=n, citas_por_confirmar=citas_por_confirmar, **ctx)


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


def da_en_adopcion(n: Optional[Perfil]) -> bool:
    """Refugios, centros de adopción y ONG publican mascotas en la zona de Adopciones de Pawibook."""
    return bool(n and n.categoria in cat.ENTIDADES_ADOPCION)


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
        "seguidores": db.query(func.count(Seguimiento.id)).filter(Seguimiento.perfil_id == n.id).scalar(),
        "seguidores_30": db.query(func.count(Seguimiento.id)).filter(
            Seguimiento.perfil_id == n.id, Seguimiento.creado >= hace_30).scalar(),
        "publicaciones": db.query(func.count(Publicacion.id)).filter(Publicacion.perfil_id == n.id).scalar(),
        "me_gusta": db.query(func.count(MeGusta.id)).filter(MeGusta.publicacion_id.in_(de_mis_posts)).scalar(),
        "comentarios": db.query(func.count(Comentario.id)).filter(
            Comentario.publicacion_id.in_(de_mis_posts), Comentario.perfil_id != n.id).scalar(),
        "anuncios_activos": sum(1 for a in anuncios if vigente(a, hoy)),
        "anuncios_pendientes": sum(1 for a in anuncios if a.estado == "pendiente"),
        "impresiones": sum(a.impresiones or 0 for a in anuncios),
        "clics": sum(a.clics or 0 for a in anuncios),
        "productos": db.query(func.count(Producto.id)).filter(Producto.perfil_id == n.id).scalar(),
        "citas_proximas": db.query(func.count(Cita.id)).filter(
            Cita.negocio_id == n.id, Cita.estado == "confirmada", Cita.fecha >= hoy).scalar(),
        "recibe_citas": bool(m.citas.recibe_citas(db, n)),
        "calificacion": m.resenas.resumen(db, [n.id]).get(n.id),
    }
    if da_en_adopcion(n):
        de_mis_mascotas = select(MascotaAdopcion.id).where(MascotaAdopcion.refugio_id == n.id)
        stats["en_adopcion"] = db.query(func.count(MascotaAdopcion.id)).filter(
            MascotaAdopcion.refugio_id == n.id, MascotaAdopcion.estado.in_(("disponible", "reservado"))).scalar()
        stats["adoptados"] = db.query(func.count(MascotaAdopcion.id)).filter(
            MascotaAdopcion.refugio_id == n.id, MascotaAdopcion.estado == "adoptado").scalar()
        stats["solicitudes_nuevas"] = db.query(func.count(SolicitudAdopcion.id)).filter(
            SolicitudAdopcion.adopcion_id.in_(de_mis_mascotas), SolicitudAdopcion.estado == "nueva").scalar()
    avisos = (db.query(Notificacion).options(selectinload(Notificacion.actor))
              .filter(Notificacion.perfil_id == n.id).order_by(Notificacion.id.desc()).limit(8).all())
    nuevas = {x.id for x in avisos if not x.leida}
    if nuevas:
        db.query(Notificacion).filter(Notificacion.id.in_(nuevas)).update({"leida": True}, synchronize_session=False)
        db.commit()
    comentarios = (db.query(Comentario).options(selectinload(Comentario.autor))
                   .filter(Comentario.publicacion_id.in_(de_mis_posts), Comentario.perfil_id != n.id)
                   .order_by(Comentario.id.desc()).limit(5).all())
    # el recorrido guiado sale solo la primera vez (por cuenta) y cuando se pide desde el menú
    recorrido = request.query_params.get("recorrido") == "1" or RECORRIDO not in recorridos_vistos(u)
    return pagina(request, db, "negocios/panel.html", u, n, stats=stats, avisos=avisos, nuevas=nuevas,
                  comentarios=comentarios, pendientes=pendientes_perfil(n), anuncios=anuncios[:3],
                  recorrido=recorrido)


RECORRIDO = "negocios"


def recorridos_vistos(u: Usuario) -> set:
    return {x for x in (u.recorridos or "").split(",") if x}


@router.post("/recorrido")
def recorrido_visto(request: Request):
    """El recorrido guiado del panel terminó o se cerró: no volver a mostrarlo solo (ni en otro dispositivo)."""
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    vistos = recorridos_vistos(u)
    if RECORRIDO not in vistos:
        u.recorridos = ",".join(sorted(vistos | {RECORRIDO}))[:120]
        db.commit()
    return {"ok": True}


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
        db.rollback()
        return _formulario(request, db, u, negocio_activo(request, u), m.datos_desde_form(form, "entidad"), True, error)
    repetido = m.apartar_envio(db, u, form)
    if repetido is not None:  # doble toque: no se crea otro negocio
        borrar_archivo(pf.foto)
        borrar_archivo(pf.portada)
        return ir(request, "/")
    db.add(pf)
    db.flush()
    m.marcar_envio(db, form, rn(request, "/"))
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
    nombre_antes = pf.nombre
    error = await m.aplicar_formulario_perfil(db, pf, form, nuevo=False)
    if error:
        db.rollback()
        datos = m.datos_desde_form(form, "entidad")
        datos.update({"id": pf.id, "foto": pf.foto, "portada": pf.portada})
        return _formulario(request, db, u, pf, datos, False, error)
    revisar = pf.verificada and normalizar(pf.nombre) != normalizar(nombre_antes)
    if revisar:  # el ✓ se dio a un nombre: con otro nombre se revisa de nuevo con el mismo RUC
        pf.verificada, pf.verificacion, pf.verificacion_fecha, pf.verificacion_nota = False, "pendiente", datetime.now(), None
    db.commit()
    if revisar:
        seguridad.registrar("verificacion_solicitada", request, usuario=u.id, perfil=pf.id, motivo="cambio_nombre")
        m.flash(request, "Perfil actualizado. Como cambiaste el nombre, revisaremos de nuevo tu verificación con tu RUC.")
    else:
        m.flash(request, "Perfil del negocio actualizado.")
    return ir(request, "/")


@router.post("/verificacion")
async def solicitar_verificacion(request: Request):
    """El negocio envía su RUC; un admin lo revisa en la SUNAT y le da el ✓ (main.admin_verificacion)."""
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    form = await request.form()
    ruc = ruc_valido(form.get("ruc"))
    if not ruc:
        m.flash(request, "Ese RUC no es válido: revisa que tenga los 11 dígitos de tu ficha RUC.", "error")
        return ir(request, "/#verificacion")
    if n.verificada and ruc == n.ruc:
        m.flash(request, "Tu negocio ya está verificado con ese RUC.")
        return ir(request, "/")
    n.ruc = ruc
    n.verificada, n.verificacion, n.verificacion_fecha, n.verificacion_nota = False, "pendiente", datetime.now(), None
    db.commit()
    seguridad.registrar("verificacion_solicitada", request, usuario=u.id, perfil=n.id)
    m.flash(request, "¡Listo! Revisaremos tu RUC en la SUNAT y te avisaremos aquí.")
    return ir(request, "/#verificacion")


@router.post("/perfil/{pid}/eliminar")
async def eliminar_negocio(request: Request, pid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    pf = negocio_propio(u, pid)
    if pf.oficial:  # si se borrara, seed.asegurar_cuenta_oficial la volvería a crear al reiniciar
        m.flash(request, "La cuenta oficial de Pawibook no se puede eliminar.", "error")
        return ir(request, f"/perfil/{pid}/editar")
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
    m.limpiar_historias(db)
    ahora = datetime.now()
    historias = (db.query(Historia).options(selectinload(Historia.vistas).selectinload(VistaHistoria.perfil))
                 .filter(Historia.perfil_id == n.id, Historia.expira > ahora).order_by(Historia.creado.desc()).all())
    return pagina(request, db, "negocios/publicaciones.html", u, n, posts=posts, historias=historias, ahora=ahora,
                  max_historias=m.MAX_HISTORIAS_DIA)


@router.post("/publicar")
async def publicar(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    form = await request.form()
    if m.apartar_envio(db, u, form) is not None:  # la misma publicación otra vez
        return ir(request, "/publicaciones")
    error = await m.crear_publicacion(db, n, form)
    if error:
        db.rollback()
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
    otros = {x.perfil_id for x in post.comentarios if x.perfil_id != autor.id}
    for pid_otro in otros:
        m.notificar(db, pid_otro, "comentario", f"{autor.nombre} respondió: “{texto[:80]}”",
                    f"/p/{autor.handle}#post-{pid}", actor_id=autor.id, clave=f"respuesta:{c.id}:{pid_otro}")
    etiquetas.al_comentar(db, c, post, autor, omitir=otros)  # los etiquetados que no recibieron «respondió»
    db.commit()
    m.flash(request, "Respuesta publicada.")
    return ir(request, f"/publicaciones#post-{pid}")


@router.post("/comentario/{cid}/corazon")
def corazon_comentario(request: Request, cid: int):
    """El negocio da (o quita) un corazón a un comentario en sus propias publicaciones."""
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    c = db.get(Comentario, cid)
    post = db.get(Publicacion, c.publicacion_id) if c else None
    autor = next((x for x in mis_negocios(u) if post and x.id == post.perfil_id), None)
    if not autor or c.perfil_id == autor.id:
        raise HTTPException(404)
    m.alternar_corazon_comentario(db, c, autor)
    return ir(request, f"/publicaciones#post-{post.id}")


# =================================================================== historias

@router.post("/historias")
async def subir_historia(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    error = await m.crear_historia(db, n, await request.form())
    m.flash(request, error or f"Historia publicada como {n.nombre}. Tus seguidores la verán arriba de su inicio "
                              "durante 24 horas.", "error" if error else "ok")
    return ir(request, "/publicaciones#historias")


@router.post("/historia/{hid}/eliminar")
def eliminar_historia(request: Request, hid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    if not m.borrar_historia(db, u, hid):
        raise HTTPException(404)
    m.flash(request, "Historia eliminada.")
    return ir(request, "/publicaciones#historias")


# =================================================================== anuncios

@router.get("/anuncios", response_class=HTMLResponse)
def anuncios(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    lista = db.query(Anuncio).filter(Anuncio.perfil_id == n.id).order_by(Anuncio.id.desc()).all()
    return pagina(request, db, "negocios/anuncios.html", u, n, anuncios=lista)


@router.post("/anuncios/nuevo")
async def crear_anuncio(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    form = await request.form()
    titulo = (form.get("titulo") or "").strip()[:120]
    texto = (form.get("texto") or "").strip()[:600]
    if not titulo:
        m.flash(request, "El anuncio necesita un título.", "error")
        return ir(request, "/anuncios")
    # Todos los anuncios son gratis: el tipo (dónde aparece) sale de la categoría
    categoria = form.get("categoria") if form.get("categoria") in cat.CATEGORIAS_ANUNCIO else "promocion"
    tipo = cat.CATEGORIAS_ANUNCIO[categoria][1]
    plan = form.get("duracion") if form.get("duracion") in cat.DURACIONES_ANUNCIO else "mes"
    try:
        imagen = await guardar_imagen(form.get("imagen"), "anuncios", 1200)
    except ValueError as e:
        m.flash(request, str(e), "error")
        return ir(request, "/anuncios")
    db.add(Anuncio(perfil_id=n.id, tipo=tipo, categoria=categoria, titulo=titulo, texto=texto, imagen=imagen,
                   enlace=url_segura(form.get("enlace"))[:300] or None, plan=plan, estado="pendiente"))
    db.commit()
    m.flash(request, "Anuncio enviado. Es gratis: se publica cuando el equipo de Pawibook lo revise.")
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


# =================================================================== adopciones (refugios)

ORDEN_ESTADOS = {clave: i for i, clave in enumerate(cat.ESTADOS_ADOPCION)}


def _adopcion_propia(request: Request, db, aid: int):
    u = m.requiere_usuario(request, db)
    a = db.get(MascotaAdopcion, aid)
    if not a or a.refugio_id not in {x.id for x in mis_negocios(u)}:
        raise HTTPException(404)
    return u, a


def adopcion_a_datos(a: Optional[MascotaAdopcion]) -> dict:
    if not a:
        return {"especie": "perro", "vacunado": False, "desparasitado": False, "esterilizado": False}
    meses = a.edad_meses
    return {"id": a.id, "nombre": a.nombre, "especie": a.especie, "raza": a.raza, "sexo": a.sexo, "tamano": a.tamano,
            "anios": meses // 12 if meses is not None else "", "meses": meses % 12 if meses is not None else "",
            "descripcion": a.descripcion, "requisitos": a.requisitos, "vacunado": a.vacunado,
            "desparasitado": a.desparasitado, "esterilizado": a.esterilizado, "foto": a.foto}


async def aplicar_formulario_adopcion(a: MascotaAdopcion, form) -> Optional[str]:
    nombre = (form.get("nombre") or "").strip()[:120]
    if len(nombre) < 2:
        return "Escribe el nombre de la mascota."
    if form.get("especie") not in cat.ESPECIES:
        return "Elige la especie."
    a.nombre = nombre
    a.especie = form.get("especie")
    a.raza = (form.get("raza") or "").strip()[:120]
    a.sexo = form.get("sexo") if form.get("sexo") in cat.SEXOS else None
    a.tamano = form.get("tamano") if form.get("tamano") in cat.TAMANOS else None
    a.nacimiento_aprox = nacimiento_desde_edad(form.get("anios"), form.get("meses"))
    a.descripcion = (form.get("descripcion") or "").strip()[:2000]
    a.requisitos = (form.get("requisitos") or "").strip()[:1000]
    a.vacunado = form.get("vacunado") == "1"
    a.desparasitado = form.get("desparasitado") == "1"
    a.esterilizado = form.get("esterilizado") == "1"
    try:
        foto = await guardar_imagen(form.get("foto"), "adopciones", 1200)
    except ValueError as e:
        return str(e)
    if foto:
        borrar_archivo(a.foto)
        a.foto = foto
    elif form.get("quitar_foto") == "1":
        borrar_archivo(a.foto)
        a.foto = None
    return None


def _form_adopcion(request, db, u, n, datos, error=None, codigo=200):
    respuesta = pagina(request, db, "negocios/adopcion_form.html", u, n, datos=datos, error=error)
    respuesta.status_code = codigo
    return respuesta


def avisar_solicitante(db, s: SolicitudAdopcion, texto: str, clave: str):
    """Notificación para la familia (en su mascota, si tiene alguna; la cuenta puede no tener mascotas)."""
    destino = m.mascota_para_avisos(s.usuario)
    if destino:
        m.notificar(db, destino, "adopcion", texto, "/adopciones?tab=solicitudes", clave=clave)


@router.get("/adopciones", response_class=HTMLResponse)
def adopciones(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    mascotas, solicitudes, nuevas = [], [], Counter()
    if da_en_adopcion(n):
        mascotas = db.query(MascotaAdopcion).filter(MascotaAdopcion.refugio_id == n.id).all()
        mascotas.sort(key=lambda a: (ORDEN_ESTADOS.get(a.estado, 9), -a.id))
        solicitudes = (db.query(SolicitudAdopcion)
                       .join(MascotaAdopcion, SolicitudAdopcion.adopcion_id == MascotaAdopcion.id)
                       .options(selectinload(SolicitudAdopcion.adopcion), selectinload(SolicitudAdopcion.usuario))
                       .filter(MascotaAdopcion.refugio_id == n.id)
                       .order_by(SolicitudAdopcion.id.desc()).limit(200).all())
        nuevas = Counter(s.adopcion_id for s in solicitudes if s.estado == "nueva")
    return pagina(request, db, "negocios/adopciones.html", u, n, mascotas=mascotas, solicitudes=solicitudes,
                  nuevas=nuevas, da_en_adopcion=da_en_adopcion(n))


@router.get("/adopciones/nueva", response_class=HTMLResponse)
def nueva_adopcion_form(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    if not da_en_adopcion(n):
        return ir(request, "/adopciones")
    return _form_adopcion(request, db, u, n, adopcion_a_datos(None))


@router.post("/adopciones/nueva")
async def crear_adopcion(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    if not da_en_adopcion(n):
        raise HTTPException(403)
    form = await request.form()
    a = MascotaAdopcion(refugio_id=n.id, estado="disponible")
    error = await aplicar_formulario_adopcion(a, form)
    if error:
        datos = {k: form.get(k) for k in ("nombre", "especie", "raza", "sexo", "tamano", "anios", "meses",
                                          "descripcion", "requisitos")}
        datos.update({k: form.get(k) == "1" for k in ("vacunado", "desparasitado", "esterilizado")})
        return _form_adopcion(request, db, u, n, datos, error, 400)
    db.add(a)
    db.commit()
    m.flash(request, f"{a.nombre} ya aparece en la zona de Adopciones de Pawibook. ¡Ojalá encuentre hogar pronto!")
    return ir(request, "/adopciones")


@router.get("/adopciones/{aid}/editar", response_class=HTMLResponse)
def editar_adopcion_form(request: Request, aid: int):
    db = m.obtener_db(request)
    u, a = _adopcion_propia(request, db, aid)
    request.session["negocio_id"] = a.refugio_id
    return _form_adopcion(request, db, u, a.refugio, adopcion_a_datos(a))


@router.post("/adopciones/{aid}/editar")
async def editar_adopcion(request: Request, aid: int):
    db = m.obtener_db(request)
    u, a = _adopcion_propia(request, db, aid)
    form = await request.form()
    error = await aplicar_formulario_adopcion(a, form)
    if error:
        db.rollback()
        datos = {k: form.get(k) for k in ("nombre", "especie", "raza", "sexo", "tamano", "anios", "meses",
                                          "descripcion", "requisitos")}
        datos.update({k: form.get(k) == "1" for k in ("vacunado", "desparasitado", "esterilizado")})
        datos.update({"id": a.id, "foto": a.foto})
        return _form_adopcion(request, db, u, a.refugio, datos, error, 400)
    db.commit()
    m.flash(request, f"Datos de {a.nombre} actualizados.")
    return ir(request, "/adopciones")


@router.post("/adopciones/{aid}/estado")
async def estado_adopcion(request: Request, aid: int):
    db = m.obtener_db(request)
    u, a = _adopcion_propia(request, db, aid)
    estado = (await request.form()).get("estado")
    if estado not in cat.ESTADOS_ADOPCION or estado == a.estado:
        return ir(request, "/adopciones")
    a.estado = estado
    a.adoptado_en = datetime.now() if estado == "adoptado" else None
    if estado == "adoptado":
        # Las familias que seguían esperando respuesta se enteran de que ya encontró hogar
        for s in db.query(SolicitudAdopcion).filter(SolicitudAdopcion.adopcion_id == a.id,
                                                    SolicitudAdopcion.estado == "nueva"):
            s.estado, s.respondida = "cerrada", datetime.now()
            avisar_solicitante(db, s, f"🏡 {a.nombre} ya encontró hogar. Gracias por postular: hay más mascotas "
                                      "esperando una familia.", f"solicitud-cerrada:{s.id}")
        m.flash(request, f"🎉 ¡{a.nombre} ya tiene hogar! Ahora aparece en «Adoptados» de Pawibook.")
    else:
        m.flash(request, f"{a.nombre}: {cat.ESTADOS_ADOPCION[estado][0].lower()}.")
    db.commit()
    return ir(request, "/adopciones")


@router.post("/adopciones/{aid}/eliminar")
def eliminar_adopcion(request: Request, aid: int):
    db = m.obtener_db(request)
    u, a = _adopcion_propia(request, db, aid)
    nombre = a.nombre
    borrar_archivo(a.foto)
    db.delete(a)  # sus solicitudes se borran en cascada
    db.commit()
    m.flash(request, f"Se quitó a {nombre} de Adopciones.")
    return ir(request, "/adopciones")


@router.post("/solicitudes/{sid}/responder")
async def responder_solicitud(request: Request, sid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    s = db.get(SolicitudAdopcion, sid)
    if not s or s.adopcion.refugio_id not in {x.id for x in mis_negocios(u)}:
        raise HTTPException(404)
    accion = (await request.form()).get("accion")
    nuevo = {"aceptar": "aceptada", "rechazar": "rechazada"}.get(accion)
    if not nuevo or s.estado == "cerrada" or s.estado == nuevo:
        return ir(request, "/adopciones")
    a, refugio = s.adopcion, s.adopcion.refugio
    s.estado, s.respondida = nuevo, datetime.now()
    base = m.url_publica()
    if nuevo == "aceptada":
        if a.estado == "disponible":
            a.estado = "reservado"  # ya hay una familia en proceso
        avisar_solicitante(db, s, f"🎉 {refugio.nombre} aceptó tu solicitud para adoptar a {a.nombre}. "
                                  "Te contactarán pronto.", f"solicitud-aceptada:{s.id}")
        m.flash(request, f"Solicitud aceptada. Le avisamos a {s.usuario.nombre}; {a.nombre} quedó «en proceso».")
    else:
        avisar_solicitante(db, s, f"{refugio.nombre} eligió a otra familia para {a.nombre}. ¡Gracias por querer "
                                  "adoptar!", f"solicitud-rechazada:{s.id}")
        m.flash(request, f"Le avisamos a {s.usuario.nombre} que esta vez eligieron a otra familia.")
    db.commit()
    correos.enviar_en_segundo_plano(s.usuario.email, *correos.correo_respuesta_adopcion(
        s.usuario.nombre, a.nombre, refugio.nombre, nuevo == "aceptada",
        f"{base}/adopciones?tab=solicitudes" if nuevo == "aceptada" else f"{base}/adopciones"))
    return ir(request, f"/adopciones#solicitud-{s.id}")


# =================================================================== catálogo de productos y servicios

def producto_a_datos(pr: Optional[Producto]) -> dict:
    if not pr:
        return {"tipo": "producto", "disponible": True, "moneda": cat.MONEDA_PREDETERMINADA}
    return {"id": pr.id, "tipo": pr.tipo, "nombre": pr.nombre, "descripcion": pr.descripcion, "precio": pr.precio,
            "moneda": pr.moneda, "imagen": pr.imagen, "disponible": pr.disponible}


def _pagina_catalogo(request, db, u, n, datos, error=None, codigo=200):
    productos = db.query(Producto).filter(Producto.perfil_id == n.id).order_by(Producto.id.desc()).all()
    respuesta = pagina(request, db, "negocios/catalogo.html", u, n, productos=productos, datos=datos, error=error)
    respuesta.status_code = codigo
    return respuesta


@router.get("/catalogo", response_class=HTMLResponse)
def catalogo(request: Request, editar: int = 0):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    actual = db.get(Producto, editar) if editar else None
    if actual and actual.perfil_id != n.id:
        actual = None
    return _pagina_catalogo(request, db, u, n, producto_a_datos(actual))


@router.post("/catalogo/guardar")
async def guardar_producto(request: Request):
    db = m.obtener_db(request)
    u, n = requiere_negocio(request, db)
    form = await request.form()
    pid = a_int(form.get("id"))
    if pid:
        pr = db.get(Producto, pid)
        if not pr or pr.perfil_id not in {x.id for x in mis_negocios(u)}:
            raise HTTPException(404)
    else:
        if db.query(func.count(Producto.id)).filter(Producto.perfil_id == n.id).scalar() >= cat.MAX_PRODUCTOS:
            m.flash(request, f"Puedes tener hasta {cat.MAX_PRODUCTOS} productos y servicios. Elimina alguno antes.",
                    "error")
            return ir(request, "/catalogo")
        pr = Producto(perfil_id=n.id)
    datos = {"id": pid, "tipo": form.get("tipo"), "nombre": (form.get("nombre") or "").strip(),
             "descripcion": (form.get("descripcion") or "").strip(), "precio": (form.get("precio") or "").strip(),
             "moneda": moneda_valida(form.get("moneda")), "imagen": pr.imagen,
             "disponible": form.get("disponible") == "1"}
    if len(datos["nombre"]) < 2:
        return _pagina_catalogo(request, db, u, n, datos, "Escribe el nombre del producto o servicio.", 400)
    try:
        imagen = await guardar_imagen(form.get("imagen"), "productos", 900)
    except ValueError as e:
        return _pagina_catalogo(request, db, u, n, datos, str(e), 400)
    pr.tipo = datos["tipo"] if datos["tipo"] in cat.TIPOS_PRODUCTO else "producto"
    pr.nombre = datos["nombre"][:120]
    pr.descripcion = datos["descripcion"][:600]
    pr.moneda = datos["moneda"]
    pr.precio = limpiar_precio(datos["precio"], pr.moneda)[:40] or None
    pr.disponible = datos["disponible"]
    if imagen:
        borrar_archivo(pr.imagen)
        pr.imagen = imagen
    elif form.get("quitar_imagen") == "1":
        borrar_archivo(pr.imagen)
        pr.imagen = None
    if not pid:
        db.add(pr)
    db.commit()
    m.flash(request, f"«{pr.nombre}» {'actualizado' if pid else 'agregado a tu catálogo'}.")
    return ir(request, "/catalogo")


def _producto_propio(request: Request, db, pid: int) -> Producto:
    u = m.requiere_usuario(request, db)
    pr = db.get(Producto, pid)
    if not pr or pr.perfil_id not in {x.id for x in mis_negocios(u)}:
        raise HTTPException(404)
    return pr


@router.post("/catalogo/{pid}/disponible")
def alternar_producto(request: Request, pid: int):
    db = m.obtener_db(request)
    pr = _producto_propio(request, db, pid)
    pr.disponible = not pr.disponible
    db.commit()
    return ir(request, "/catalogo")


@router.post("/catalogo/{pid}/eliminar")
def eliminar_producto(request: Request, pid: int):
    db = m.obtener_db(request)
    pr = _producto_propio(request, db, pid)
    borrar_archivo(pr.imagen)
    db.delete(pr)
    db.commit()
    m.flash(request, "Producto eliminado del catálogo.")
    return ir(request, "/catalogo")
