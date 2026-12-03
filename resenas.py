"""Calificaciones de los negocios: las familias les dan de 1 a 5 estrellas con un comentario opcional y el negocio
responde en público desde Pawibook Negocios (/business/resenas).

- Una calificación por cuenta y negocio (se puede cambiar o borrar). No se califica al propio negocio ni a la
  cuenta oficial «Pawibook».
- Quien califica se muestra como «La familia de…» (main.nombre_familia): nunca con el nombre del dueño.
- El admin puede borrar una calificación ofensiva o falsa desde el perfil del negocio (queda en la auditoría).
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import selectinload

import catalogos as cat
import seguridad
from models import Perfil, Resena, Usuario
from portales import PREFIJO
from utilidades import a_int

router = APIRouter()
m = None  # módulo principal (main.py); lo fija instalar()

LIMITE_RESENAS_HORA = 10  # calificaciones nuevas o cambiadas por cuenta
MOSTRAR_EN_PERFIL = 20


def instalar(app, modulo_principal):
    global m
    m = modulo_principal
    app.include_router(router)


# =================================================================== consultas

def se_puede_calificar(negocio: Optional[Perfil]) -> bool:
    return bool(negocio and negocio.es_entidad and not negocio.oficial)


def resumen(db, ids) -> dict:
    """{perfil_id: (promedio con un decimal, cantidad)} de los negocios que tienen calificaciones."""
    ids = list(ids)
    if not ids:
        return {}
    filas = (db.query(Resena.perfil_id, func.avg(Resena.estrellas), func.count(Resena.id))
             .filter(Resena.perfil_id.in_(ids)).group_by(Resena.perfil_id).all())
    return {pid: (round(float(prom), 1), n) for pid, prom, n in filas}


def autor_de(r: Resena) -> dict:
    """Cómo se ve quien calificó: «La familia de…» y la foto de una de sus mascotas."""
    mascotas = [x for x in r.usuario.perfiles if x.presente]
    return {"nombre": m.nombre_familia(r.usuario), "mascota": mascotas[0] if mascotas else None}


def datos_perfil(db, negocio: Perfil, u: Optional[Usuario]) -> Optional[dict]:
    """Lo que muestra la tarjeta «Calificaciones» del perfil público de un negocio."""
    if not se_puede_calificar(negocio):
        return None
    lista = (db.query(Resena).options(selectinload(Resena.usuario).selectinload(Usuario.perfiles))
             .filter(Resena.perfil_id == negocio.id).order_by(Resena.id.desc()).all())
    n = len(lista)
    mia = next((r for r in lista if u and r.usuario_id == u.id), None)
    return {
        "n": n,
        "promedio": round(sum(r.estrellas for r in lista) / n, 1) if n else None,
        "barras": [(e, sum(1 for r in lista if r.estrellas == e)) for e in range(5, 0, -1)],
        "lista": [(r, autor_de(r)) for r in lista[:MOSTRAR_EN_PERFIL]],
        "hay_mas": n > MOSTRAR_EN_PERFIL,
        "mia": mia,
        "puede": bool(u and negocio.usuario_id != u.id),
        "como": m.nombre_familia(u) if u else "",
    }


# =================================================================== familias

@router.post("/p/{handle}/resena")
async def calificar(request: Request, handle: str):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    negocio = db.query(Perfil).filter(Perfil.handle == handle).first()
    if not se_puede_calificar(negocio):
        raise HTTPException(404)
    volver = RedirectResponse(f"/p/{negocio.handle}#calificaciones", 303)
    if negocio.usuario_id == u.id:
        m.flash(request, "No puedes calificar a tu propio negocio.", "error")
        return volver
    form = await request.form()
    estrellas = a_int(form.get("estrellas"))
    if estrellas not in cat.NOMBRES_ESTRELLAS:
        m.flash(request, "Elige de 1 a 5 estrellas.", "error")
        return volver
    if m.intentos_agotados(request, ("resena", f"u{u.id}", LIMITE_RESENAS_HORA, 3600)):
        m.flash(request, "Calificaste muchas veces en poco tiempo. Inténtalo más tarde.", "error")
        return volver
    texto = (form.get("texto") or "").strip()[:cat.MAX_TEXTO_RESENA]
    r = db.query(Resena).filter(Resena.perfil_id == negocio.id, Resena.usuario_id == u.id).first()
    nueva = r is None
    if nueva:
        r = Resena(perfil_id=negocio.id, usuario_id=u.id)
        db.add(r)
    else:
        r.editado = datetime.now()
    r.estrellas, r.texto = estrellas, texto
    db.flush()
    if nueva:  # el aviso al negocio sale una vez (los cambios posteriores no vuelven a avisar)
        m.notificar(db, negocio.id, "resena",
                    f"{'⭐' * estrellas} {m.nombre_familia(u)} calificó a {negocio.nombre}"
                    + (f": “{texto[:80]}”" if texto else "."),
                    f"{PREFIJO}/resenas#resena-{r.id}", clave=f"resena:{r.id}")
    db.commit()
    m.flash(request, "¡Gracias por tu calificación! Ayuda a otras familias a elegir." if nueva
            else "Actualizamos tu calificación.")
    return volver


@router.post("/resena/{rid}/eliminar")
def eliminar(request: Request, rid: int):
    """La borra quien la escribió o un admin (p. ej. si es ofensiva o falsa)."""
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    r = db.get(Resena, rid)
    if not r or (r.usuario_id != u.id and not u.es_admin):
        raise HTTPException(404)
    handle = r.negocio.handle
    if r.usuario_id != u.id:
        seguridad.registrar("admin_resena_eliminada", request, usuario=u.id, resena=r.id, perfil=r.perfil_id)
    db.delete(r)
    db.commit()
    m.flash(request, "Calificación eliminada.")
    return RedirectResponse(f"/p/{handle}#calificaciones", 303)


# =================================================================== negocios

@router.get(PREFIJO + "/resenas", response_class=HTMLResponse)
def pagina_negocio(request: Request):
    db = m.obtener_db(request)
    u, n = m.negocios.requiere_negocio(request, db)
    lista = (db.query(Resena).options(selectinload(Resena.usuario).selectinload(Usuario.perfiles))
             .filter(Resena.perfil_id == n.id).order_by(Resena.id.desc()).limit(300).all())
    total = len(lista)
    return m.negocios.pagina(
        request, db, "negocios/resenas.html", u, n,
        resenas=[(r, autor_de(r)) for r in lista], total=total,
        promedio=round(sum(r.estrellas for r in lista) / total, 1) if total else None,
        sin_responder=sum(1 for r in lista if not r.respuesta),
        barras=[(e, sum(1 for r in lista if r.estrellas == e)) for e in range(5, 0, -1)])


@router.post(PREFIJO + "/resena/{rid}/responder")
async def responder(request: Request, rid: int):
    """El negocio responde (o cambia / quita su respuesta) en público."""
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    r = db.get(Resena, rid)
    if not r or r.perfil_id not in {x.id for x in m.negocios.mis_negocios(u)}:
        raise HTTPException(404)
    texto = ((await request.form()).get("respuesta") or "").strip()[:cat.MAX_TEXTO_RESENA]
    primera = not r.respuesta and bool(texto)
    r.respuesta, r.respondida = (texto or None), (datetime.now() if texto else None)
    if primera:
        destino = m.mascota_para_avisos(r.usuario)
        if destino:
            m.notificar(db, destino, "resena", f"{r.negocio.nombre} respondió tu calificación: “{texto[:80]}”",
                        f"/p/{r.negocio.handle}#resena-{r.id}", actor_id=r.perfil_id,
                        clave=f"resena-respuesta:{r.id}")
    db.commit()
    m.flash(request, "Respuesta publicada." if texto else "Quitaste tu respuesta.")
    return RedirectResponse(m.portales.rn(request, f"/resenas#resena-{r.id}"), 303)
