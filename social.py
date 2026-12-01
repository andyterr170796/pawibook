"""Iniciar sesión con Google o Facebook (OAuth 2.0). Ambos son gratis; cada uno se activa con sus claves:

    GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET    Google Cloud Console > APIs y servicios > Credenciales >
                                               "ID de cliente de OAuth" de tipo "Aplicación web"
    FACEBOOK_APP_ID / FACEBOOK_APP_SECRET      developers.facebook.com > tu app > "Inicio de sesión con Facebook"

Dirección de regreso que hay que registrar en cada proveedor (sale de PAWIBOOK_URL_PUBLICA):
    https://pawibook.com/auth/google/callback      https://pawibook.com/auth/facebook/callback
    (en tu PC: http://localhost:8001/auth/google/callback)

Seguridad:
- "state" aleatorio de un solo uso guardado en la sesión (nadie puede completar un inicio de sesión ajeno);
  en Google además PKCE (S256).
- El código se canjea directamente entre el servidor y el proveedor: el secreto nunca llega al navegador.
- Solo se aceptan correos verificados por el proveedor.
- La dirección de regreso sale de PAWIBOOK_URL_PUBLICA, nunca de la cabecera Host.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

PROVEEDORES = {
    "google": {
        "nombre": "Google",
        "autorizar": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "perfil": "https://openidconnect.googleapis.com/v1/userinfo",
        "id": "GOOGLE_CLIENT_ID", "secreto": "GOOGLE_CLIENT_SECRET",
        "alcance": "openid email profile",
    },
    "facebook": {
        "nombre": "Facebook",
        # Sin versión fija: Facebook usa la versión configurada en la app (las versiones viejas caducan).
        "autorizar": "https://www.facebook.com/dialog/oauth",
        "token": "https://graph.facebook.com/oauth/access_token",
        "perfil": "https://graph.facebook.com/me",
        "id": "FACEBOOK_APP_ID", "secreto": "FACEBOOK_APP_SECRET",
        "alcance": "email,public_profile",
    },
}


class ErrorSocial(Exception):
    """Algo falló con el proveedor: el mensaje se puede mostrar tal cual a la persona."""


def _credenciales(proveedor: str):
    p = PROVEEDORES[proveedor]
    return os.getenv(p["id"], "").strip(), os.getenv(p["secreto"], "").strip()


def configurado(proveedor: str) -> bool:
    return proveedor in PROVEEDORES and all(_credenciales(proveedor))


def ocultos() -> set:
    """Proveedores cuyo botón no se muestra aunque tengan claves (PAWIBOOK_OCULTAR_PROVEEDORES=facebook).
    Sirve mientras Meta o Google aprueban la app: el enlace directo /auth/<proveedor> sigue funcionando
    para probar con la cuenta del administrador."""
    return {p.strip().lower() for p in os.getenv("PAWIBOOK_OCULTAR_PROVEEDORES", "").split(",") if p.strip()}


def disponibles() -> list:
    """[(clave, nombre)] de los proveedores con claves configuradas y no ocultos, para mostrar sus botones."""
    return [(clave, p["nombre"]) for clave, p in PROVEEDORES.items() if configurado(clave) and clave not in ocultos()]


def nuevo_verificador() -> str:
    return secrets.token_urlsafe(48)


def _desafio(verificador: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verificador.encode("ascii")).digest()).decode("ascii").rstrip("=")


def url_autorizacion(proveedor: str, regreso: str, estado: str, verificador: str) -> str:
    p = PROVEEDORES[proveedor]
    cliente, _ = _credenciales(proveedor)
    params = {"client_id": cliente, "redirect_uri": regreso, "response_type": "code", "scope": p["alcance"],
              "state": estado}
    if proveedor == "google":
        params.update({"code_challenge": _desafio(verificador), "code_challenge_method": "S256",
                       "prompt": "select_account"})
    return p["autorizar"] + "?" + urllib.parse.urlencode(params)


def _pedir(url: str, datos: Optional[dict] = None, token: Optional[str] = None) -> dict:
    """GET (o POST con formulario) que devuelve JSON. Cualquier fallo se convierte en ErrorSocial."""
    cuerpo = urllib.parse.urlencode(datos).encode("ascii") if datos is not None else None
    cabeceras = {"Accept": "application/json", "User-Agent": "Pawibook/1.0"}
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    peticion = urllib.request.Request(url, data=cuerpo, headers=cabeceras, method="POST" if cuerpo else "GET")
    try:
        with urllib.request.urlopen(peticion, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detalle = e.read()[:300].decode("utf-8", "replace")
        print(f"  [social] El proveedor respondió {e.code}: {detalle}")
    except Exception as e:  # red, DNS, tiempo de espera, JSON inválido
        print(f"  [social] No se pudo hablar con el proveedor: {type(e).__name__}")
    raise ErrorSocial("No pudimos completar el inicio de sesión. Inténtalo otra vez en un momento.")


def obtener_perfil(proveedor: str, codigo: str, regreso: str, verificador: str) -> dict:
    """Canjea el código y devuelve {"sujeto", "email", "nombre"} con un correo verificado por el proveedor."""
    p = PROVEEDORES[proveedor]
    cliente, secreto = _credenciales(proveedor)
    if proveedor == "google":
        token = _pedir(p["token"], {"code": codigo, "client_id": cliente, "client_secret": secreto,
                                    "redirect_uri": regreso, "grant_type": "authorization_code",
                                    "code_verifier": verificador}).get("access_token")
        if not token:
            raise ErrorSocial("Google no confirmó el inicio de sesión. Inténtalo otra vez.")
        datos = _pedir(p["perfil"], token=token)
        if not datos.get("email") or datos.get("email_verified") is not True:
            raise ErrorSocial("Tu cuenta de Google no tiene un correo verificado.")
        return {"sujeto": str(datos.get("sub") or ""), "email": datos["email"], "nombre": datos.get("name") or ""}

    token = _pedir(p["token"] + "?" + urllib.parse.urlencode({
        "client_id": cliente, "client_secret": secreto, "redirect_uri": regreso, "code": codigo})).get("access_token")
    if not token:
        raise ErrorSocial("Facebook no confirmó el inicio de sesión. Inténtalo otra vez.")
    prueba = hmac.new(secreto.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()
    datos = _pedir(p["perfil"] + "?" + urllib.parse.urlencode({
        "fields": "id,name,email", "access_token": token, "appsecret_proof": prueba}))
    if not datos.get("email"):
        raise ErrorSocial("Tu cuenta de Facebook no comparte un correo confirmado. Revisa que tenga correo, o "
                          "crea tu cuenta con correo y contraseña.")
    return {"sujeto": str(datos.get("id") or ""), "email": datos["email"], "nombre": datos.get("name") or ""}
