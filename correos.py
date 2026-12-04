"""Correos de Pawibook enviados con Resend (https://resend.com).

Configuración en .env:
    RESEND_API_KEY=re_...                                  (secreto: nunca va al código ni a Git)
    RESEND_FROM=Pawibook <notificaciones@pawibook.com>     (pawibook.com verificado en Resend)
    RESEND_REPLY_TO=...                                    (opcional; vacío = CORREO_PAWIBOOK)

Mientras pawibook.com no esté verificado en Resend, se puede probar con el remitente de pruebas
onboarding@resend.dev, que solo entrega al correo dueño de la cuenta de Resend:
    python correos.py tu@correo.com --pruebas

Los correos se envían en un hilo aparte: la página responde enseguida y, en "olvidé mi contraseña",
el tiempo de respuesta no delata si el correo está registrado.
"""
import base64
import html
import json
import os
import threading
import urllib.error
import urllib.request
from datetime import datetime
from typing import Optional

import seguridad

API_RESEND = "https://api.resend.com/emails"
REMITENTE_PRUEBAS = "Pawibook <onboarding@resend.dev>"
SITIO_WEB = "pawibook.com"
# El correo de Pawibook (buzón de Microsoft 365): contacto en la web, a dónde llegan las respuestas a los correos y
# lo que se muestra en el pie. Es el único que se muestra al público (nunca el de la cuenta administradora).
CORREO_PAWIBOOK = "notificaciones@pawibook.com"

# Dominios de cuentas ficticias (demo, admin local, ejemplos): enviarles correos solo genera rebotes y
# daña la reputación del remitente en Resend.
DOMINIOS_SIN_ENVIO = {"example.com", "example.org", "example.net", "localhost"}
SUFIJOS_SIN_ENVIO = (".local", ".demo", ".test", ".invalid", ".example", ".localhost")

# Estados que devuelve enviar()
ENVIADO, NO_CONFIGURADO, OMITIDO, FALLIDO = "ENVIADO", "NO_CONFIGURADO", "OMITIDO", "FALLIDO"

# Colores de la marca (los mismos de :root en static/css/pawibook.css)
AZUL, AZUL_900, AZUL_100 = "#013A6F", "#172B53", "#D7E0EC"
VERDE, VERDE_50 = "#87AD56", "#EEF3E2"
CREMA, CREMA_2 = "#F8F5EC", "#FAF8F1"
ARENA, ARENA_50, ARENA_TEXTO = "#E6D39E", "#F8F0D6", "#6B5418"
TEXTO, TEXTO_2, TEXTO_3, BORDE = "#1B2A42", "#4E5A6B", "#667180", "#E9E4D7"
FUENTE = "'Nunito','Segoe UI',Arial,Helvetica,sans-serif"
FUENTE_TITULO = "'Fredoka','Arial Rounded MT Bold','Segoe UI',Arial,Helvetica,sans-serif"

# La huella del logo viaja dentro del correo (imagen en línea, cid:) y no depende de que el sitio esté publicado.
ID_LOGO = "pawibook-logo"
RUTA_LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "img", "correo-icono.png")
_logo_b64 = None


def _clave() -> str:
    return os.getenv("RESEND_API_KEY", "").strip()


def configurado() -> bool:
    return bool(_clave())


def remitente() -> str:
    return os.getenv("RESEND_FROM", "").strip() or REMITENTE_PRUEBAS


def es_destino_entregable(email: str) -> bool:
    email = (email or "").strip().lower()
    if email.count("@") != 1:
        return False
    dominio = email.split("@", 1)[1]
    return bool(dominio) and dominio not in DOMINIOS_SIN_ENVIO and not dominio.endswith(SUFIJOS_SIN_ENVIO)


def _logo_base64() -> Optional[str]:
    global _logo_b64
    if _logo_b64 is None:
        try:
            with open(RUTA_LOGO, "rb") as f:
                _logo_b64 = base64.b64encode(f.read()).decode("ascii")
        except OSError:
            _logo_b64 = ""
    return _logo_b64 or None


def enviar(destino: str, asunto: str, html_cuerpo: str, texto: str, remitente_forzado: Optional[str] = None) -> str:
    """Envía un correo con Resend. No lanza excepciones: devuelve el estado y lo registra."""
    if not es_destino_entregable(destino):
        seguridad.registrar("correo_omitido", destino=seguridad.ocultar_email(destino), asunto=asunto)
        return OMITIDO
    if not configurado():
        seguridad.registrar("correo_no_configurado", destino=seguridad.ocultar_email(destino), asunto=asunto)
        return NO_CONFIGURADO
    datos = {"from": remitente_forzado or remitente(), "to": [destino], "subject": asunto,
             "html": html_cuerpo, "text": texto}
    datos["reply_to"] = os.getenv("RESEND_REPLY_TO", "").strip() or CORREO_PAWIBOOK  # las respuestas llegan a Pawibook
    logo = _logo_base64()
    if logo and f"cid:{ID_LOGO}" in html_cuerpo:
        datos["attachments"] = [{"content": logo, "filename": "pawibook.png", "content_id": ID_LOGO}]
    peticion = urllib.request.Request(
        API_RESEND, data=json.dumps(datos).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {_clave()}", "Content-Type": "application/json",
                 "User-Agent": "Pawibook/1.0"},
    )
    try:
        with urllib.request.urlopen(peticion, timeout=15) as r:
            r.read()
        seguridad.registrar("correo_enviado", destino=seguridad.ocultar_email(destino), asunto=asunto)
        return ENVIADO
    except urllib.error.HTTPError as e:
        detalle = e.read()[:300].decode("utf-8", "replace")
        seguridad.registrar("correo_fallido", destino=seguridad.ocultar_email(destino), asunto=asunto,
                            estado=e.code, detalle=detalle)
        print(f"  [correo] Resend rechazó el envío ({e.code}): {detalle}")
    except Exception as e:  # red caída, DNS, tiempo de espera
        seguridad.registrar("correo_fallido", destino=seguridad.ocultar_email(destino), asunto=asunto,
                            detalle=type(e).__name__)
        print(f"  [correo] No se pudo enviar con Resend: {type(e).__name__}")
    return FALLIDO


def enviar_en_segundo_plano(destino: str, asunto: str, html_cuerpo: str, texto: str):
    threading.Thread(target=enviar, args=(destino, asunto, html_cuerpo, texto), daemon=True).start()


# =================================================================== diseño

def _plantilla(titulo: str, cuerpo_html: str, url_base: str = "", subtitulo: str = "", preencabezado: str = "") -> str:
    """Marco común de todos los correos: marca con la huella, franja ámbar, título en azul y pie.

    Maquetado con tablas y estilos en línea, que es lo que respetan Gmail, Outlook y Apple Mail.
    """
    del url_base  # el pie muestra el sitio de la marca; los enlaces van en el cuerpo
    sub = (f'<div style="font-family:{FUENTE};font-size:15px;line-height:1.5;color:{AZUL_100};margin-top:8px">'
           f"{html.escape(subtitulo)}</div>") if subtitulo else ""
    oculto = (f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;font-size:1px">'
              f"{html.escape(preencabezado)}</div>") if preencabezado else ""
    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light only">
<meta name="supported-color-schemes" content="light">
<title>{html.escape(titulo)}</title>
<link href="https://fonts.googleapis.com/css2?family=Fredoka:wght@600&family=Nunito:wght@400;700;800&display=swap" rel="stylesheet">
</head>
<body style="margin:0;padding:0;background:{CREMA}">
{oculto}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{CREMA}">
  <tr><td align="center" style="padding:28px 12px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
           style="max-width:600px;background:#FFFFFF;border:1px solid {BORDE};border-radius:18px;overflow:hidden">
      <tr><td style="padding:22px 28px 18px">
        <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
          <td style="vertical-align:middle;padding-right:12px">
            <img src="cid:{ID_LOGO}" width="54" height="54" alt="" style="display:block;border:0;width:54px;height:54px">
          </td>
          <td style="vertical-align:middle">
            <div style="font-family:{FUENTE_TITULO};font-size:31px;font-weight:700;line-height:1;letter-spacing:-0.5px">
              <span style="color:{AZUL}">Pawi</span><span style="color:{VERDE}">book</span>
            </div>
            <div style="font-family:{FUENTE};font-size:13px;font-weight:700;color:{TEXTO_2};margin-top:6px">
              La red social de tu mejor amigo
            </div>
          </td>
        </tr></table>
      </td></tr>
      <tr><td style="height:5px;line-height:5px;font-size:0;background:{VERDE}">&nbsp;</td></tr>
      <tr><td style="background:{AZUL};padding:26px 28px">
        <div style="font-family:{FUENTE_TITULO};font-size:24px;font-weight:700;line-height:1.25;color:#FFFFFF">
          {html.escape(titulo)}
        </div>
        {sub}
      </td></tr>
      <tr><td style="padding:28px;font-family:{FUENTE};font-size:16px;line-height:1.6;color:{TEXTO}">
        {cuerpo_html}
      </td></tr>
      <tr><td style="background:{CREMA_2};border-top:1px solid {BORDE};padding:20px 28px;font-family:{FUENTE};
                     font-size:12px;line-height:1.6;color:{TEXTO_3}">
        <span style="font-weight:800;color:{AZUL}">Pawi</span><span style="font-weight:800;color:{VERDE}">book</span>
        &nbsp;·&nbsp; {SITIO_WEB} &nbsp;·&nbsp; <a href="mailto:{CORREO_PAWIBOOK}" style="color:{TEXTO_3}">{CORREO_PAWIBOOK}</a><br>
        Correo de servicio: lo recibes por tu cuenta en Pawibook, no es publicidad.
      </td></tr>
    </table>
  </td></tr>
</table>
</body>
</html>"""


def _boton(texto: str, enlace: str) -> str:
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:24px 0">'
            f'<tr><td style="border-radius:12px;background:{AZUL}">'
            f'<a href="{html.escape(enlace)}" style="display:inline-block;padding:14px 26px;border-radius:12px;'
            f'font-family:{FUENTE};font-size:16px;font-weight:800;color:#FFFFFF;text-decoration:none">'
            f"{html.escape(texto)}</a></td></tr></table>")


def _nota(texto_html: str) -> str:
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:22px 0">'
            f'<tr><td style="background:{ARENA_50};border-left:4px solid {ARENA};border-radius:10px;padding:14px 16px;'
            f'font-family:{FUENTE};font-size:14px;line-height:1.55;color:{ARENA_TEXTO}">{texto_html}</td></tr></table>')


def _p(texto_html: str, estilo: str = "") -> str:
    return f'<p style="margin:0 0 14px;{estilo}">{texto_html}</p>'


# =================================================================== correos

def correo_recuperacion(nombre: str, enlace: str, minutos: int, url_base: str) -> tuple:
    asunto = "Restablece tu contraseña de Pawibook"
    cuerpo = (
        _p(f"Hola <b>{html.escape(nombre)}</b>, recibimos una solicitud para cambiar la contraseña de tu cuenta.")
        + _boton("Crear nueva contraseña", enlace)
        + _nota(f"El enlace vence en <b>{minutos} minutos</b> y solo se puede usar una vez. Si no lo pediste tú, "
                "ignora este mensaje: tu contraseña no cambiará.")
        + _p(f"Si el botón no funciona, copia este enlace en tu navegador:<br>"
             f'<span style="word-break:break-all;color:{AZUL}">{html.escape(enlace)}</span>',
             f"font-size:12px;color:{TEXTO_3}")
    )
    texto = (f"Hola {nombre},\n\nRestablece tu contraseña de Pawibook aquí:\n{enlace}\n\n"
             f"El enlace vence en {minutos} minutos y solo se puede usar una vez. "
             "Si no lo pediste tú, ignora este mensaje.")
    return asunto, _plantilla("Restablecer contraseña", cuerpo, url_base,
                              preencabezado="Tu enlace para crear una contraseña nueva."), texto


def correo_verificacion(nombre: str, enlace: str, horas: int, url_base: str, negocio: bool = False) -> tuple:
    """Confirmar el correo al registrarse con contraseña: la cuenta no se puede usar hasta abrir el enlace."""
    asunto = "Confirma tu correo para activar tu cuenta de Pawibook"
    que = ("crear el perfil de tu negocio y aparecer en el mapa de las familias de tu zona" if negocio
           else "crear el perfil de tu mascota y hacer amigos en tu barrio")
    cuerpo = (
        _p(f"Hola <b>{html.escape(nombre)}</b>, ¡gracias por unirte a Pawibook!")
        + _p(f"Para activar tu cuenta, confirma que este correo es tuyo. Luego podrás {que}.")
        + _boton("Confirmar mi correo", enlace)
        + _nota(f"El enlace vence en <b>{horas} horas</b>. Si no creaste esta cuenta, ignora este mensaje: "
                "la cuenta no se activará.")
        + _p(f"Si el botón no funciona, copia este enlace en tu navegador:<br>"
             f'<span style="word-break:break-all;color:{AZUL}">{html.escape(enlace)}</span>',
             f"font-size:12px;color:{TEXTO_3}")
    )
    texto = (f"Hola {nombre}, ¡gracias por unirte a Pawibook!\n\nConfirma tu correo para activar tu cuenta:\n"
             f"{enlace}\n\nEl enlace vence en {horas} horas. Si no creaste esta cuenta, ignora este mensaje.")
    return asunto, _plantilla("Confirma tu correo", cuerpo, url_base,
                              subtitulo="Un paso más y tu cuenta estará lista.",
                              preencabezado="Abre el enlace para activar tu cuenta de Pawibook."), texto


def correo_bienvenida(nombre: str, url_base: str) -> tuple:
    asunto = "¡Te damos la bienvenida a Pawibook! 🐾"
    enlace = f"{url_base}/perfil/nuevo"
    cuerpo = (
        _p(f"Hola <b>{html.escape(nombre)}</b>, ¡qué bueno tenerte en Pawibook!")
        + _p("Crea el perfil de tu mascota para hacer amigos en tu barrio, llevar su calendario de vacunas y "
             "citas, y recibir alertas de mascotas perdidas cerca de ti.")
        + _boton("Crear el perfil de mi mascota", enlace)
        + _p("Si no creaste esta cuenta, escríbenos respondiendo este correo.", f"font-size:13px;color:{TEXTO_2}")
    )
    texto = (f"Hola {nombre}, ¡qué bueno tenerte en Pawibook!\n\nCrea el perfil de tu mascota aquí:\n{enlace}\n\n"
             "Si no creaste esta cuenta, responde este correo.")
    return asunto, _plantilla("Tu cuenta está lista", cuerpo, url_base,
                              subtitulo="Ya eres parte de la red social de tu mejor amigo.",
                              preencabezado="Crea el perfil de tu mascota y empieza a hacer amigos."), texto


def correo_bienvenida_negocio(nombre: str, url_negocios: str) -> tuple:
    """Bienvenida de quien se registra desde Pawibook Negocios (url_negocios = base del portal Negocios)."""
    asunto = "¡Te damos la bienvenida a Pawibook Negocios! 🐾"
    enlace = f"{url_negocios}/perfil/nuevo"
    cuerpo = (
        _p(f"Hola <b>{html.escape(nombre)}</b>, gracias por sumar tu negocio a Pawibook.")
        + _p("Crea el perfil de tu veterinaria, tienda, refugio, restaurante o servicio: aparecerás en el mapa y en "
             "las búsquedas de las familias de tu zona, podrás publicar novedades para tus seguidores y promocionarte "
             "con anuncios.")
        + _boton("Crear el perfil de mi negocio", enlace)
        + _nota("Es la misma cuenta de Pawibook: si también tienes mascotas, las manejas en el portal de familias "
                "sin crear otra cuenta.")
        + _p("Si no creaste esta cuenta, escríbenos respondiendo este correo.", f"font-size:13px;color:{TEXTO_2}")
    )
    texto = (f"Hola {nombre}, gracias por sumar tu negocio a Pawibook.\n\nCrea el perfil de tu negocio aquí:\n{enlace}\n\n"
             "Si no creaste esta cuenta, responde este correo.")
    return asunto, _plantilla("Tu cuenta de Negocios está lista", cuerpo, url_negocios,
                              subtitulo="Que las familias con mascotas de tu zona te encuentren.",
                              preencabezado="Crea el perfil de tu negocio y aparece en el mapa de Pawibook."), texto


def correo_password_cambiada(nombre: str, url_base: str) -> tuple:
    asunto = "Tu contraseña de Pawibook cambió"
    enlace = f"{url_base}/recuperar"
    cuerpo = (
        _p(f"Hola <b>{html.escape(nombre)}</b>, la contraseña de tu cuenta de Pawibook acaba de cambiar y cerramos "
           "las sesiones abiertas en otros dispositivos.")
        + _nota("<b>¿No fuiste tú?</b> Restablece tu contraseña ahora mismo para recuperar el control de tu cuenta.")
        + _boton("Restablecer contraseña", enlace)
    )
    texto = (f"Hola {nombre}, la contraseña de tu cuenta de Pawibook acaba de cambiar.\n\n"
             f"Si no fuiste tú, restablécela ahora: {enlace}")
    return asunto, _plantilla("Aviso de seguridad", cuerpo, url_base,
                              preencabezado="La contraseña de tu cuenta acaba de cambiar."), texto


def correo_cuenta_eliminada(nombre: str, url_base: str) -> tuple:
    """Confirmación de que la cuenta y sus datos se borraron (la persona la eliminó desde Mi cuenta)."""
    asunto = "Tu cuenta de Pawibook se eliminó"
    cuerpo = (
        _p(f"Hola <b>{html.escape(nombre)}</b>, eliminamos tu cuenta de Pawibook y todos sus datos: perfiles, "
           "fotos, publicaciones, historias, avisos y solicitudes.")
        + _p("Gracias por haber sido parte de la comunidad. Si algún día quieres volver, puedes crear una cuenta "
             "nueva cuando quieras. 🐾")
        + _nota("<b>¿No fuiste tú?</b> Alguien entró con tu contraseña. Responde este correo para avisarnos y "
                "cambia esa contraseña donde la uses.")
    )
    texto = (f"Hola {nombre}, eliminamos tu cuenta de Pawibook y todos sus datos.\n\n"
             "Si no fuiste tú, responde este correo para avisarnos.")
    return asunto, _plantilla("Cuenta eliminada", cuerpo, url_base,
                              preencabezado="Eliminamos tu cuenta y todos sus datos."), texto


def correo_solicitud_adopcion(refugio: str, mascota: str, solicitante: str, enlace: str) -> tuple:
    """Al refugio: una familia quiere adoptar (enlace = página de Adopciones en Pawibook Negocios)."""
    asunto = f"🏡 Nueva solicitud para adoptar a {mascota}"
    cuerpo = (
        _p(f"Hola, equipo de <b>{html.escape(refugio)}</b>:")
        + _p(f"<b>{html.escape(solicitante)}</b> quiere adoptar a <b>{html.escape(mascota)}</b> y te dejó un mensaje "
             "con sus datos de contacto.")
        + _boton("Ver la solicitud", enlace)
        + _nota("Cuando decidas, marca la solicitud como aceptada o no seleccionada: Pawibook le avisará a la familia.")
    )
    texto = (f"{solicitante} quiere adoptar a {mascota}. Revisa la solicitud en Pawibook Negocios:\n{enlace}")
    return asunto, _plantilla("Nueva solicitud de adopción", cuerpo, enlace,
                              preencabezado=f"{solicitante} quiere adoptar a {mascota}."), texto


def correo_respuesta_adopcion(nombre: str, mascota: str, refugio: str, aceptada: bool, enlace: str) -> tuple:
    """A la familia: el refugio respondió su solicitud (enlace = sus solicitudes en Pawibook)."""
    if aceptada:
        asunto = f"🎉 {refugio} aceptó tu solicitud para adoptar a {mascota}"
        cuerpo = (
            _p(f"Hola <b>{html.escape(nombre)}</b>, ¡buenas noticias!")
            + _p(f"<b>{html.escape(refugio)}</b> aceptó tu solicitud para adoptar a <b>{html.escape(mascota)}</b>. "
                 "Te contactarán al teléfono que dejaste para coordinar los siguientes pasos.")
            + _boton("Ver mi solicitud", enlace)
            + _nota("Adoptar es gratis: desconfía si te piden pagar por la mascota. Los refugios pueden pedir una "
                    "visita o un compromiso de esterilización y vacunas.")
        )
        texto = (f"Hola {nombre}, {refugio} aceptó tu solicitud para adoptar a {mascota}. "
                 f"Te contactarán pronto.\n{enlace}")
    else:
        asunto = f"Sobre tu solicitud para adoptar a {mascota}"
        cuerpo = (
            _p(f"Hola <b>{html.escape(nombre)}</b>, gracias por querer darle un hogar a "
               f"<b>{html.escape(mascota)}</b>.")
            + _p(f"Esta vez <b>{html.escape(refugio)}</b> eligió a otra familia, pero hay muchas mascotas esperando "
                 "una oportunidad como la que ofreces.")
            + _boton("Ver mascotas en adopción", enlace)
        )
        texto = (f"Hola {nombre}, esta vez {refugio} eligió a otra familia para {mascota}. "
                 f"Mira otras mascotas en adopción:\n{enlace}")
    return asunto, _plantilla("Tu solicitud de adopción", cuerpo, enlace,
                              preencabezado=f"{refugio} respondió tu solicitud."), texto


def correo_invitacion_familia(quien: str, mascota: str, enlace: str, dias: int, url_base: str) -> tuple:
    """Invitación para sumarse como otro dueño de una mascota (familia.py)."""
    asunto = f"🐾 {quien} te invita a ser parte de la familia de {mascota} en Pawibook"
    cuerpo = (
        _p(f"Hola, <b>{html.escape(quien)}</b> te invita a compartir el perfil de <b>{html.escape(mascota)}</b> en "
           "Pawibook.")
        + _p("Podrán publicar como su mascota, llevar juntos su calendario de vacunas y citas, y tener un chat y notas "
             "solo para ustedes.")
        + _boton("Ver la invitación", enlace)
        + _nota(f"El enlace vence en {dias} días y sirve una sola vez. Si aún no tienes cuenta, créala con este "
                "mismo correo y vuelve a abrir el enlace.")
        + _p("Si no conoces a quien te invita, ignora este correo.", f"font-size:13px;color:{TEXTO_2}")
    )
    texto = (f"{quien} te invita a compartir el perfil de {mascota} en Pawibook.\n\nVer la invitación: {enlace}\n\n"
             f"El enlace vence en {dias} días. Si no conoces a quien te invita, ignora este correo.")
    return asunto, _plantilla("Te invitan a una familia", cuerpo, url_base, preencabezado=asunto), texto


def correo_cita_nueva(negocio: str, quien: str, servicio: str, fecha: str, hora: str, enlace: str) -> tuple:
    """Al negocio: una familia pidió una cita (enlace = sus citas en Pawibook Negocios)."""
    asunto = f"📅 Nueva cita por confirmar: {servicio}, {fecha} a las {hora}"
    cuerpo = (
        _p(f"Hola, equipo de <b>{html.escape(negocio)}</b>:")
        + _p(f"<b>{html.escape(quien)}</b> pidió una cita de <b>{html.escape(servicio)}</b> para el "
             f"<b>{html.escape(fecha)}</b> a las <b>{html.escape(hora)}</b>.")
        + _boton("Confirmar o responder", enlace)
        + _nota("Mientras la confirmas, ese horario queda apartado. Si no puedes atender, márcalo como «No puedo» "
                "y Pawibook le avisará a la familia para que elija otro.")
    )
    texto = (f"{quien} pidió una cita de {servicio} para el {fecha} a las {hora}. Confírmala en Pawibook "
             f"Negocios:\n{enlace}")
    return asunto, _plantilla("Nueva cita por confirmar", cuerpo, enlace,
                              preencabezado=f"{quien} pidió una cita: {servicio}, {fecha} {hora}."), texto


def correo_cita_respuesta(nombre: str, negocio: str, servicio: str, fecha: str, hora: str, confirmada: bool,
                          nota: str, direccion: str, enlace_citas: str, enlace_otra: str) -> tuple:
    """A la familia: el negocio confirmó su cita o no puede atenderla en ese horario."""
    detalle = _nota(f"<b>{html.escape(negocio)}</b>: “{html.escape(nota)}”") if nota else ""
    if confirmada:
        asunto = f"✅ Cita confirmada en {negocio}: {fecha} a las {hora}"
        cuerpo = (
            _p(f"Hola <b>{html.escape(nombre)}</b>, ¡tu cita está confirmada!")
            + _p(f"<b>{html.escape(servicio)}</b> en <b>{html.escape(negocio)}</b>, el <b>{html.escape(fecha)}</b> "
                 f"a las <b>{html.escape(hora)}</b>." + (f"<br>📍 {html.escape(direccion)}" if direccion else ""))
            + detalle
            + _boton("Ver mis citas", enlace_citas)
            + _p("Si no puedes ir, cancélala desde «Mis citas» para que otra familia pueda usar ese horario.",
                 f"font-size:13px;color:{TEXTO_2}")
        )
        texto = (f"Hola {nombre}, {negocio} confirmó tu cita de {servicio} el {fecha} a las {hora}."
                 + (f"\nDirección: {direccion}" if direccion else "") + (f"\n{negocio}: {nota}" if nota else "")
                 + f"\n\nTus citas: {enlace_citas}")
    else:
        asunto = f"{negocio} no puede atenderte el {fecha} a las {hora}"
        cuerpo = (
            _p(f"Hola <b>{html.escape(nombre)}</b>, <b>{html.escape(negocio)}</b> no puede atender tu cita de "
               f"<b>{html.escape(servicio)}</b> el {html.escape(fecha)} a las {html.escape(hora)}.")
            + detalle
            + _boton("Elegir otro horario", enlace_otra)
        )
        texto = (f"Hola {nombre}, {negocio} no puede atender tu cita de {servicio} el {fecha} a las {hora}."
                 + (f"\n{negocio}: {nota}" if nota else "") + f"\n\nElige otro horario: {enlace_otra}")
    return asunto, _plantilla("Tu cita", cuerpo, enlace_citas, preencabezado=asunto), texto


def correo_cita_cancelada(nombre: str, servicio: str, fecha: str, hora: str, quien: str, al_negocio: bool,
                          enlace: str, nota: str = "") -> tuple:
    """Aviso de cita cancelada: al negocio (la canceló la familia) o a la familia (la canceló el negocio)."""
    if al_negocio:
        asunto = f"❌ {quien} canceló su cita del {fecha} a las {hora}"
        cuerpo = (
            _p(f"Hola, equipo de <b>{html.escape(nombre)}</b>:")
            + _p(f"<b>{html.escape(quien)}</b> canceló su cita de <b>{html.escape(servicio)}</b> del "
                 f"{html.escape(fecha)} a las {html.escape(hora)}. Ese horario volvió a quedar libre.")
            + _boton("Ver mi agenda", enlace)
        )
        texto = f"{quien} canceló su cita de {servicio} del {fecha} a las {hora}.\n{enlace}"
    else:
        asunto = f"❌ {quien} canceló tu cita del {fecha} a las {hora}"
        cuerpo = (
            _p(f"Hola <b>{html.escape(nombre)}</b>, <b>{html.escape(quien)}</b> canceló tu cita de "
               f"<b>{html.escape(servicio)}</b> del {html.escape(fecha)} a las {html.escape(hora)}.")
            + (_nota(f"<b>{html.escape(quien)}</b>: “{html.escape(nota)}”") if nota else "")
            + _boton("Elegir otro horario", enlace)
        )
        texto = (f"Hola {nombre}, {quien} canceló tu cita de {servicio} del {fecha} a las {hora}."
                 + (f"\n{quien}: {nota}" if nota else "") + f"\n\nElige otro horario: {enlace}")
    return asunto, _plantilla("Cita cancelada", cuerpo, enlace, preencabezado=asunto), texto


MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
FUNCIONES = [
    ("🐾", "Perfiles y amigos", "Tu mascota con su propio perfil; amigos por raza, edad o cercanía."),
    ("📅", "Calendario con alertas", "Vacunas, citas al veterinario y cumpleaños, sin olvidos."),
    ("🗺️", "Mapa pet friendly", "Veterinarias, tiendas, parques y restaurantes que reciben mascotas."),
    ("🚨", "Perdidos y encontrados", "Alertas a los vecinos de la zona cuando una mascota se pierde."),
]


def _tarjeta(emoji: str, titulo: str, texto: str) -> str:
    return (f'<td width="50%" valign="top" style="padding:6px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            f'<tr><td style="background:{VERDE_50};border-radius:14px;padding:16px">'
            f'<div style="font-size:26px;line-height:1">{emoji}</div>'
            f'<div style="font-family:{FUENTE};font-size:15px;font-weight:800;color:{AZUL_900};margin-top:8px">'
            f"{html.escape(titulo)}</div>"
            f'<div style="font-family:{FUENTE};font-size:13px;line-height:1.5;color:{TEXTO_2};margin-top:4px">'
            f"{html.escape(texto)}</div></td></tr></table></td>")


def correo_prueba(url_base: str = "", remitente_usado: str = "") -> tuple:
    ahora = datetime.now()
    cuando = f"{ahora.day} de {MESES[ahora.month - 1]} de {ahora.year}, {ahora:%H:%M}"
    de = remitente_usado or remitente()
    filas = "".join(f"<tr>{_tarjeta(*FUNCIONES[i])}{_tarjeta(*FUNCIONES[i + 1])}</tr>" for i in (0, 2))
    boton = _boton("Visitar Pawibook", url_base) if url_base.startswith("https://") else ""
    cuerpo = (
        _p("¡Hola! 👋")
        + _p("Si estás leyendo esto, <b>Pawibook ya puede enviar correos</b>. Así se verán los mensajes que reciban "
             "las familias y entidades que usan la red social de su mejor amigo.")
        + f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
          f'style="margin:18px -6px">{filas}</table>'
        + _nota("Por este medio llegarán la <b>recuperación de contraseña</b>, la <b>bienvenida</b> a cada cuenta "
                "nueva y los <b>avisos de seguridad</b>.")
        + boton
        + f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="font-family:{FUENTE};'
          f'font-size:13px;line-height:1.7;color:{TEXTO_2}">'
          f'<tr><td style="padding-right:12px;color:{TEXTO_3}">Remitente</td><td>{html.escape(de)}</td></tr>'
          f'<tr><td style="padding-right:12px;color:{TEXTO_3}">Enviado</td><td>{cuando}</td></tr>'
          f'<tr><td style="padding-right:12px;color:{TEXTO_3}">Servicio</td><td>Resend</td></tr></table>'
    )
    texto = ("¡Hola! Si estás leyendo esto, Pawibook ya puede enviar correos.\n\n"
             + "\n".join(f"- {t}: {d}" for _, t, d in FUNCIONES)
             + "\n\nPor este medio llegarán la recuperación de contraseña, la bienvenida y los avisos de seguridad."
             + f"\n\nRemitente: {de}\nEnviado: {cuando}\n\nPawibook · {SITIO_WEB}")
    return ("Correo de prueba de Pawibook 🐾",
            _plantilla("¡Hola! Este es un correo de prueba", cuerpo, url_base,
                       subtitulo="Así se verán los correos de Pawibook.",
                       preencabezado="Pawibook ya puede enviar correos con los colores de la marca."),
            texto)


def enviar_prueba(destino: str, url_base: str = "", usar_remitente_de_pruebas: bool = False) -> str:
    de = REMITENTE_PRUEBAS if usar_remitente_de_pruebas else remitente()
    asunto, html_cuerpo, texto = correo_prueba(url_base, de)
    return enviar(destino, asunto, html_cuerpo, texto, remitente_forzado=de)


def vista_previa(ruta: str, url_base: str = "") -> str:
    """Guarda el correo de prueba como .html para verlo en el navegador (la huella va incrustada)."""
    _, html_cuerpo, _ = correo_prueba(url_base)
    logo = _logo_base64()
    if logo:
        html_cuerpo = html_cuerpo.replace(f"cid:{ID_LOGO}", f"data:image/png;base64,{logo}")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(html_cuerpo)
    return ruta


if __name__ == "__main__":
    # python correos.py tu@correo.com              -> correo de prueba con RESEND_FROM
    # python correos.py tu@correo.com --pruebas    -> con onboarding@resend.dev (antes de verificar el dominio)
    # python correos.py --vista prueba.html        -> solo guarda la vista previa, no envía
    import sys

    from utilidades import cargar_env

    cargar_env()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--vista" in sys.argv:
        print("Vista previa:", vista_previa(args[0] if args else "correo-prueba.html"))
        sys.exit(0)
    if len(args) != 1:
        sys.exit("Uso: python correos.py tu@correo.com [--pruebas]   |   python correos.py --vista archivo.html")
    de_pruebas = "--pruebas" in sys.argv
    print("Remitente:", REMITENTE_PRUEBAS if de_pruebas else remitente(),
          "| Resend configurado:", "sí" if configurado() else "no (falta RESEND_API_KEY en .env)")
    resultado = enviar_prueba(args[0], usar_remitente_de_pruebas=de_pruebas)
    print("Resultado:", resultado)
    if resultado == FALLIDO and not de_pruebas:
        print("Si Resend dice que el dominio no está verificado, revisa Domains en resend.com o prueba con --pruebas.")
