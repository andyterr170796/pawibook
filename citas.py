"""Citas en línea: el negocio publica sus turnos de mañana y tarde por hora y los servicios que atiende; una familia
elige servicio, día y hora libres y pide la cita; el negocio la confirma o dice que no puede, y Pawibook le avisa a
la familia (notificación y correo). Confirmada, la cita entra al calendario de la mascota con su alerta.

Familias:  /p/{handle}/cita (pedir), /citas (mis citas), /citas/{id}/cancelar
Negocios:  /business/citas (agenda del día por horas, por confirmar y configuración), /business/citas/configurar,
           /business/citas/{id}/responder, /business/citas/{id}/cancelar

- Un turno está ocupado cuando ya tiene tantas citas (por confirmar o confirmadas) como cupos.
- Cada cuenta puede tener hasta MAX_CITAS_ACTIVAS citas por venir en un mismo negocio.
- Solo el negocio ve el nombre, el correo y el teléfono de quien pide la cita.
"""
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import selectinload

import catalogos as cat
import correos
from models import AgendaCitas, Cita, Evento, Perfil
from portales import PREFIJO
from utilidades import DIAS, MESES, a_fecha, a_int

router = APIRouter()
m = None  # módulo principal (main.py); lo fija instalar()

ACTIVAS = ("pendiente", "confirmada")
LIMITE_CITAS_HORA = 10  # pedidos de cita por cuenta
HORA = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def instalar(app, modulo_principal):
    global m
    m = modulo_principal
    app.include_router(router)


# =================================================================== ayudas

def minutos(hhmm: str) -> int:
    h, mi = hhmm.split(":")
    return int(h) * 60 + int(mi)


def hhmm(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def fecha_cita(d: date) -> str:
    """«jueves 3 de diciembre» (con el año si no es el actual)."""
    texto = f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]}"
    return texto + (f" de {d.year}" if d.year != date.today().year else "")


def horario_de(agenda: Optional[AgendaCitas]) -> dict:
    """Horario guardado ({"0": {"am": ["09:00", "13:00"], ...}}), validado: lo que no sirve se ignora."""
    try:
        datos = json.loads(agenda.horario or "{}") if agenda else {}
    except ValueError:
        datos = {}
    limpio = {}
    for d in range(7):
        dia = datos.get(str(d)) if isinstance(datos, dict) else None
        for turno in cat.TURNOS_CITA:
            rango = dia.get(turno) if isinstance(dia, dict) else None
            if (isinstance(rango, list) and len(rango) == 2 and all(isinstance(x, str) and HORA.match(x) for x in rango)
                    and minutos(rango[0]) < minutos(rango[1])):
                limpio.setdefault(str(d), {})[turno] = rango
    return limpio


def servicios_de(agenda: Optional[AgendaCitas]) -> list:
    return [s.strip()[:120] for s in (agenda.servicios or "").splitlines() if s.strip()][:cat.MAX_SERVICIOS_CITA] \
        if agenda else []


def agenda_de(db, negocio_id: int) -> Optional[AgendaCitas]:
    return db.query(AgendaCitas).filter(AgendaCitas.perfil_id == negocio_id).first()


def recibe_citas(db, negocio: Optional[Perfil]) -> Optional[AgendaCitas]:
    """La agenda del negocio si está recibiendo citas (activa y con algún turno)."""
    if not negocio or not negocio.es_entidad or negocio.oficial:
        return None
    agenda = agenda_de(db, negocio.id)
    return agenda if agenda and agenda.activa and horario_de(agenda) else None


def ids_con_citas(db, ids) -> set:
    """De estos negocios, los que reciben citas en línea (para marcarlos en Buscar y en el mapa)."""
    ids = list(ids)
    if not ids:
        return set()
    return {a.perfil_id for a in db.query(AgendaCitas).filter(AgendaCitas.perfil_id.in_(ids),
                                                             AgendaCitas.activa.is_(True)) if horario_de(a)}


def citas_activas(db, negocio_id: int, desde: date, hasta: date) -> list:
    return (db.query(Cita).filter(Cita.negocio_id == negocio_id, Cita.estado.in_(ACTIVAS),
                                  Cita.fecha >= desde, Cita.fecha <= hasta).all())


def turnos_del_dia(agenda: AgendaCitas, horario: dict, dia: date, tomadas: list, ahora: datetime) -> list:
    """Turnos de un día: [(turno 'am'|'pm', 'HH:MM', libre)]. Un turno se llena con `cupos` citas que se crucen
    con él (por confirmar o confirmadas). Los que empiezan en menos de ANTICIPACION_CITA_MIN no se ofrecen."""
    duracion = agenda.duracion or 30
    limite = ahora + timedelta(minutes=cat.ANTICIPACION_CITA_MIN)
    resultado = []
    for turno, (desde, hasta) in horario.get(str(dia.weekday()), {}).items():
        t = minutos(desde)
        while t + duracion <= minutos(hasta):
            inicio = datetime(dia.year, dia.month, dia.day) + timedelta(minutes=t)
            cruzan = sum(1 for c in tomadas if minutos(c.hora) < t + duracion and t < minutos(c.hora) + c.duracion)
            resultado.append((turno, hhmm(t), inicio >= limite and cruzan < (agenda.cupos or 1)))
            t += duracion
    resultado.sort(key=lambda x: x[1])
    return resultado


def dias_con_turnos(db, negocio: Perfil, agenda: AgendaCitas, ahora: datetime) -> list:
    """Próximos días con algún turno libre: [(fecha, {'am': [...], 'pm': [...]})]."""
    horario = horario_de(agenda)
    hoy = ahora.date()
    hasta = hoy + timedelta(days=max(1, min(agenda.dias_adelante or 30, cat.MAX_DIAS_ADELANTE)))
    por_dia = defaultdict(list)
    for c in citas_activas(db, negocio.id, hoy, hasta):
        por_dia[c.fecha].append(c)
    dias = []
    d = hoy
    while d <= hasta:
        libres = {}
        for turno, hora, libre in turnos_del_dia(agenda, horario, d, por_dia[d], ahora):
            if libre:
                libres.setdefault(turno, []).append(hora)
        if libres:
            dias.append((d, libres))
        d += timedelta(days=1)
    return dias


def turno_libre(db, negocio: Perfil, agenda: AgendaCitas, dia: date, hora: str, ahora: datetime) -> bool:
    hoy = ahora.date()
    if not (hoy <= dia <= hoy + timedelta(days=min(agenda.dias_adelante or 30, cat.MAX_DIAS_ADELANTE))):
        return False
    tomadas = citas_activas(db, negocio.id, dia, dia)
    return any(h == hora and libre for _, h, libre in turnos_del_dia(agenda, horario_de(agenda), dia, tomadas, ahora))


def avisar_familia(db, c: Cita, texto: str, clave: str):
    """Notificación para la familia: en la mascota de la cita o, si no eligió una, en su mascota activa."""
    destino = c.mascota_id if c.mascota and c.mascota.presente else m.mascota_para_avisos(c.usuario)
    if destino:
        m.notificar(db, destino, "cita", texto, f"/citas#cita-{c.id}", actor_id=c.negocio_id, clave=clave)


def quitar_del_calendario(db, c: Cita):
    if c.evento_id:
        ev = db.get(Evento, c.evento_id)
        if ev and ev.perfil_id == c.mascota_id:
            db.delete(ev)
        c.evento_id = None


def resumen_cita(c: Cita) -> str:
    return f"{c.servicio} el {fecha_cita(c.fecha)} a las {c.hora}"


# =================================================================== familias

def pagina_pedir(request, db, u, negocio, agenda, error=None, datos=None, codigo=200):
    p = m.perfil_activo(u, db)
    ahora = datetime.now()
    if datos is None:
        anterior = (db.query(Cita.telefono).filter(Cita.usuario_id == u.id, Cita.telefono.isnot(None))
                    .order_by(Cita.id.desc()).first())
        datos = {"telefono": anterior[0] if anterior else "", "mascota": str(p.id) if p else ""}
    activas = (db.query(Cita).filter(Cita.negocio_id == negocio.id, Cita.usuario_id == u.id,
                                     Cita.estado.in_(ACTIVAS), Cita.fecha >= ahora.date())
               .order_by(Cita.fecha, Cita.hora).all())
    respuesta = m.render(request, db, "cita.html", u, p, negocio=negocio, agenda=agenda,
                         servicios=servicios_de(agenda), dias=dias_con_turnos(db, negocio, agenda, ahora),
                         activas=activas, error=error, datos=datos, fecha_cita=fecha_cita,
                         max_activas=cat.MAX_CITAS_ACTIVAS)
    respuesta.status_code = codigo
    return respuesta


def negocio_con_citas(db, handle: str):
    negocio = db.query(Perfil).filter(Perfil.handle == handle).first()
    agenda = recibe_citas(db, negocio)
    if not agenda:
        raise HTTPException(404)
    return negocio, agenda


@router.get("/p/{handle}/cita", response_class=HTMLResponse)
def pedir_form(request: Request, handle: str):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    negocio, agenda = negocio_con_citas(db, handle)
    if negocio.usuario_id == u.id:
        return RedirectResponse(m.portales.enlace_ir(request, "negocios", "/citas"), 303)
    return pagina_pedir(request, db, u, negocio, agenda)


@router.post("/p/{handle}/cita")
async def pedir(request: Request, handle: str):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    negocio, agenda = negocio_con_citas(db, handle)
    if negocio.usuario_id == u.id:
        raise HTTPException(403)
    form = await request.form()
    servicios = servicios_de(agenda)
    datos = {k: (form.get(k) or "").strip() for k in ("servicio", "motivo", "turno", "mascota", "telefono", "mensaje")}

    def error(texto, codigo=400):
        db.rollback()  # libera la clave del formulario: corregido, se puede volver a enviar
        return pagina_pedir(request, db, u, negocio, agenda, texto, datos, codigo)

    repetido = m.apartar_envio(db, u, form)
    if repetido is not None:  # el mismo pedido otra vez (doble toque): no se pide otra cita
        return RedirectResponse(repetido, 303)

    servicio = datos["servicio"] if datos["servicio"] in servicios else ""
    if not servicios:
        servicio = datos["motivo"][:120]
    if len(servicio) < 2:
        return error("Elige el servicio." if servicios else "Cuéntanos el motivo de la cita.")
    ahora = datetime.now()
    partes = datos["turno"].split("T")
    dia = a_fecha(partes[0]) if len(partes) == 2 else None
    hora = partes[1] if len(partes) == 2 and HORA.match(partes[1]) else None
    if not dia or not hora:
        return error("Elige el día y la hora.")
    mascota = None
    if datos["mascota"]:
        mascota = next((x for x in u.mis_perfiles if x.presente and str(x.id) == datos["mascota"]), None)
    if len(re.sub(r"\D", "", datos["telefono"])) < 6:
        return error(f"Deja un teléfono o WhatsApp para que {negocio.nombre} pueda contactarte.")
    activas = db.query(func.count(Cita.id)).filter(Cita.negocio_id == negocio.id, Cita.usuario_id == u.id,
                                                   Cita.estado.in_(ACTIVAS), Cita.fecha >= ahora.date()).scalar()
    if activas >= cat.MAX_CITAS_ACTIVAS:
        return error(f"Ya tienes {activas} citas por venir en {negocio.nombre}. Cancela alguna para pedir otra.")
    if m.intentos_agotados(request, ("cita", f"u{u.id}", LIMITE_CITAS_HORA, 3600)):
        return error("Pediste muchas citas en poco tiempo. Inténtalo más tarde.", 429)
    if not turno_libre(db, negocio, agenda, dia, hora, ahora):
        datos["turno"] = ""
        return error("Ese horario ya no está disponible. Elige otro, por favor.", 409)
    c = Cita(negocio_id=negocio.id, usuario_id=u.id, mascota_id=mascota.id if mascota else None, servicio=servicio,
             fecha=dia, hora=hora, duracion=agenda.duracion or 30, telefono=datos["telefono"][:60],
             mensaje=datos["mensaje"][:600], estado="pendiente")
    db.add(c)
    db.flush()
    m.marcar_envio(db, form, f"/citas#cita-{c.id}")
    quien = f"{u.nombre}" + (f" ({mascota.nombre})" if mascota else "")
    m.notificar(db, negocio.id, "cita", f"📅 {quien} pidió una cita: {resumen_cita(c)}. Confírmala en tu panel.",
                f"{PREFIJO}/citas?dia={dia.isoformat()}#cita-{c.id}", clave=f"cita:{c.id}")
    db.commit()
    correos.enviar_en_segundo_plano(negocio.usuario.email, *correos.correo_cita_nueva(
        negocio.nombre, quien, c.servicio, fecha_cita(c.fecha), c.hora,
        f"{m.url_publica_negocios()}/citas?dia={dia.isoformat()}"))
    m.flash(request, f"¡Listo! Pediste tu cita en {negocio.nombre}. Te avisaremos aquí y por correo cuando la "
                     "confirme.")
    return RedirectResponse(f"/citas#cita-{c.id}", 303)


@router.get("/citas", response_class=HTMLResponse)
def mis_citas(request: Request):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    p = m.perfil_activo(u, db)
    hoy = date.today()
    todas = (db.query(Cita).options(selectinload(Cita.negocio), selectinload(Cita.mascota))
             .filter(Cita.usuario_id == u.id).order_by(Cita.fecha.desc(), Cita.hora.desc()).limit(200).all())
    proximas = sorted((c for c in todas if c.estado in ACTIVAS and c.fecha >= hoy), key=lambda c: (c.fecha, c.hora))
    anteriores = [c for c in todas if c not in proximas]
    # Si aún no tiene citas: negocios que las reciben (los de su distrito primero)
    sugeridos = []
    if not todas:
        ids = [a.perfil_id for a in db.query(AgendaCitas).filter(AgendaCitas.activa.is_(True)) if horario_de(a)]
        if ids:
            sugeridos = db.query(Perfil).filter(Perfil.id.in_(ids), Perfil.tipo == "entidad").limit(60).all()
            distrito = (p.distrito or "").lower() if p else ""
            sugeridos.sort(key=lambda x: (not (distrito and (x.distrito or "").lower() == distrito),
                                          not x.verificada, x.nombre))
            sugeridos = sugeridos[:8]
    return m.render(request, db, "citas.html", u, p, proximas=proximas, anteriores=anteriores, sugeridos=sugeridos,
                    fecha_cita=fecha_cita, con_citas=ids_con_citas(db, {c.negocio_id for c in todas}))


@router.post("/citas/{cid}/cancelar")
def cancelar_familia(request: Request, cid: int):
    db = m.obtener_db(request)
    u = m.requiere_usuario(request, db)
    c = db.get(Cita, cid)
    if not c or c.usuario_id != u.id:
        raise HTTPException(404)
    if c.estado not in ACTIVAS:
        return RedirectResponse("/citas", 303)
    c.estado, c.cancelada_por, c.respondida = "cancelada", "familia", datetime.now()
    quitar_del_calendario(db, c)
    m.notificar(db, c.negocio_id, "cita", f"❌ {u.nombre} canceló su cita: {resumen_cita(c)}.",
                f"{PREFIJO}/citas?dia={c.fecha.isoformat()}#cita-{c.id}", clave=f"cita-cancelada:{c.id}")
    db.commit()
    correos.enviar_en_segundo_plano(c.negocio.usuario.email, *correos.correo_cita_cancelada(
        c.negocio.nombre, c.servicio, fecha_cita(c.fecha), c.hora, f"{u.nombre}", True,
        f"{m.url_publica_negocios()}/citas?dia={c.fecha.isoformat()}"))
    m.flash(request, f"Cancelaste tu cita en {c.negocio.nombre}. Le avisamos al negocio.")
    return RedirectResponse("/citas", 303)


# =================================================================== negocios

def cita_del_negocio(request: Request, db, cid: int):
    u = m.requiere_usuario(request, db)
    c = db.get(Cita, cid)
    if not c or c.negocio_id not in {x.id for x in m.negocios.mis_negocios(u)}:
        raise HTTPException(404)
    return u, c


@router.get(PREFIJO + "/citas", response_class=HTMLResponse)
def agenda_negocio(request: Request, dia: str = ""):
    db = m.obtener_db(request)
    u, n = m.negocios.requiere_negocio(request, db)
    agenda = agenda_de(db, n.id)
    horario = horario_de(agenda) if agenda else cat.HORARIO_CITAS_INICIAL
    ahora = datetime.now()
    hoy = ahora.date()
    elegido = a_fecha(dia) or hoy
    if not dia and agenda:  # de noche (o si hoy no atiende) se abre en el siguiente día con turnos
        for i in range(8):
            d = hoy + timedelta(days=i)
            if any(datetime.combine(d, datetime.min.time()) + timedelta(minutes=minutos(h)) > ahora
                   for _, h, _ in turnos_del_dia(agenda, horario, d, [], datetime.min)):
                elegido = d
                break
    # Próximos 14 días (desde hoy) con cuántas citas tiene cada uno
    dias = [hoy + timedelta(days=i) for i in range(14)]
    if elegido not in dias:
        dias = [elegido] + dias
    conteo = dict(db.query(Cita.fecha, func.count(Cita.id))
                  .filter(Cita.negocio_id == n.id, Cita.estado.in_(ACTIVAS), Cita.fecha.in_(dias))
                  .group_by(Cita.fecha).all())
    del_dia = (db.query(Cita).options(selectinload(Cita.usuario), selectinload(Cita.mascota))
               .filter(Cita.negocio_id == n.id, Cita.fecha == elegido).order_by(Cita.hora, Cita.id).all())
    # Vista por horas: cada turno del horario con sus citas, más las citas fuera del horario actual
    filas, usadas = [], set()
    if agenda:
        activas_dia = [c for c in del_dia if c.estado in ACTIVAS]
        for turno, hora, _ in turnos_del_dia(agenda, horario, elegido, activas_dia, datetime.min):
            t = minutos(hora)
            aqui = [c for c in del_dia if c.estado in ACTIVAS and t <= minutos(c.hora) < t + (agenda.duracion or 30)]
            usadas.update(c.id for c in aqui)
            filas.append({"turno": turno, "hora": hora, "citas": aqui,
                          "pasado": datetime.combine(elegido, datetime.min.time()) + timedelta(minutes=t) < ahora})
    fuera = [c for c in del_dia if c.estado in ACTIVAS and c.id not in usadas]
    pendientes = (db.query(Cita).options(selectinload(Cita.usuario), selectinload(Cita.mascota))
                  .filter(Cita.negocio_id == n.id, Cita.estado == "pendiente", Cita.fecha >= hoy)
                  .order_by(Cita.fecha, Cita.hora).all())
    sugeridos = cat.SERVICIOS_CITA_SUGERIDOS.get(n.categoria, [])
    return m.negocios.pagina(
        request, db, "negocios/citas.html", u, n, agenda=agenda, horario=horario, elegido=elegido, dias=dias,
        conteo=conteo, filas=filas, fuera=fuera, del_dia=del_dia, pendientes=pendientes, hoy=hoy,
        servicios_texto="\n".join(servicios_de(agenda)) if agenda else "\n".join(sugeridos),
        fecha_cita=fecha_cita, ahora=ahora)


@router.post(PREFIJO + "/citas/configurar")
async def configurar(request: Request):
    db = m.obtener_db(request)
    u, n = m.negocios.requiere_negocio(request, db)
    if n.oficial:
        raise HTTPException(403)
    form = await request.form()
    horario = {}
    for d in range(7):
        for turno in cat.TURNOS_CITA:
            if form.get(f"d{d}_{turno}") != "1":
                continue
            desde, hasta = (form.get(f"d{d}_{turno}_desde") or "").strip(), (form.get(f"d{d}_{turno}_hasta") or "").strip()
            if not (HORA.match(desde) and HORA.match(hasta)) or minutos(desde) >= minutos(hasta):
                m.flash(request, f"{cat.DIAS_SEMANA[d]} ({cat.TURNOS_CITA[turno].lower()}): la hora de inicio "
                                 "debe ser antes que la de fin.", "error")
                return m.negocios.ir(request, "/citas#configurar")
            horario.setdefault(str(d), {})[turno] = [desde, hasta]
        dia = horario.get(str(d), {})
        if "am" in dia and "pm" in dia and minutos(dia["am"][1]) > minutos(dia["pm"][0]):
            m.flash(request, f"{cat.DIAS_SEMANA[d]}: el turno de la tarde debe empezar después del de la mañana.",
                    "error")
            return m.negocios.ir(request, "/citas#configurar")
    duracion = a_int(form.get("duracion"))
    agenda = agenda_de(db, n.id) or AgendaCitas(perfil_id=n.id)
    agenda.activa = form.get("activa") == "1"
    if agenda.activa and not horario:
        m.flash(request, "Marca al menos un día y turno en que atiendes.", "error")
        return m.negocios.ir(request, "/citas#configurar")
    agenda.horario = json.dumps(horario)
    agenda.duracion = duracion if duracion in cat.DURACIONES_CITA else 30
    agenda.cupos = max(1, min(a_int(form.get("cupos")) or 1, cat.MAX_CUPOS_CITA))
    agenda.dias_adelante = max(1, min(a_int(form.get("dias_adelante")) or 30, cat.MAX_DIAS_ADELANTE))
    lineas = dict.fromkeys(s.strip()[:120] for s in (form.get("servicios") or "").splitlines() if s.strip())
    agenda.servicios = "\n".join(list(lineas)[:cat.MAX_SERVICIOS_CITA])
    agenda.indicaciones = (form.get("indicaciones") or "").strip()[:300]
    agenda.actualizado = datetime.now()
    if not agenda.id:
        db.add(agenda)
    db.commit()
    m.flash(request, "¡Listo! Las familias ya pueden pedir citas desde tu perfil." if agenda.activa
            else "Guardamos tu horario. Las citas en línea están pausadas.")
    return m.negocios.ir(request, "/citas")


@router.post(PREFIJO + "/citas/{cid}/responder")
async def responder(request: Request, cid: int):
    db = m.obtener_db(request)
    u, c = cita_del_negocio(request, db, cid)
    form = await request.form()
    accion = form.get("accion")
    nota = (form.get("nota") or "").strip()[:300]
    volver = m.negocios.ir(request, f"/citas?dia={c.fecha.isoformat()}#cita-{c.id}")
    if c.estado != "pendiente" or accion not in ("confirmar", "rechazar"):
        return volver
    n = c.negocio
    c.respondida, c.nota_negocio = datetime.now(), nota or None
    base = m.url_publica()
    if accion == "confirmar":
        c.estado = "confirmada"
        if c.mascota and c.mascota.presente:  # entra al calendario de la mascota, con alerta un día antes
            ev = Evento(perfil_id=c.mascota_id, tipo=cat.CATEGORIA_A_EVENTO.get(n.categoria, "otro"),
                        titulo=f"{c.servicio} en {n.nombre}"[:200], fecha=c.fecha, hora=c.hora,
                        lugar=(n.direccion or n.nombre)[:200], alerta_dias=1,
                        notas=f"Cita confirmada por {n.nombre} en Pawibook." + (f"\n{nota}" if nota else ""))
            db.add(ev)
            db.flush()
            c.evento_id = ev.id
        avisar_familia(db, c, f"✅ {n.nombre} confirmó tu cita: {resumen_cita(c)}.", f"cita-confirmada:{c.id}")
        m.flash(request, "Cita confirmada. Le avisamos a la familia.")
    else:
        c.estado = "rechazada"
        avisar_familia(db, c, f"{n.nombre} no puede atenderte {fecha_cita(c.fecha)} a las {c.hora}"
                              + (f": “{nota[:80]}”" if nota else ". Elige otro horario.")
                       , f"cita-rechazada:{c.id}")
        m.flash(request, "Le avisamos a la familia que ese horario no está disponible.")
    db.commit()
    correos.enviar_en_segundo_plano(c.usuario.email, *correos.correo_cita_respuesta(
        c.usuario.nombre, n.nombre, c.servicio, fecha_cita(c.fecha), c.hora, c.estado == "confirmada", nota,
        n.direccion or "", f"{base}/citas", f"{base}/p/{n.handle}/cita"))
    return volver


@router.post(PREFIJO + "/citas/{cid}/cancelar")
async def cancelar_negocio(request: Request, cid: int):
    db = m.obtener_db(request)
    u, c = cita_del_negocio(request, db, cid)
    nota = ((await request.form()).get("nota") or "").strip()[:300]
    volver = m.negocios.ir(request, f"/citas?dia={c.fecha.isoformat()}#cita-{c.id}")
    if c.estado != "confirmada":
        return volver
    c.estado, c.cancelada_por, c.respondida, c.nota_negocio = "cancelada", "negocio", datetime.now(), nota or None
    quitar_del_calendario(db, c)
    avisar_familia(db, c, f"❌ {c.negocio.nombre} canceló tu cita: {resumen_cita(c)}"
                          + (f". “{nota[:80]}”" if nota else "."), f"cita-cancelada:{c.id}")
    db.commit()
    correos.enviar_en_segundo_plano(c.usuario.email, *correos.correo_cita_cancelada(
        c.usuario.nombre, c.servicio, fecha_cita(c.fecha), c.hora, c.negocio.nombre, False,
        f"{m.url_publica()}/p/{c.negocio.handle}/cita", nota))
    m.flash(request, "Cita cancelada. Le avisamos a la familia.")
    return volver
