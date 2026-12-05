"""Dos portales en un mismo servidor: Pawibook (familias) y Pawibook Negocios (veterinarias, tiendas, refugios...).

Como Uber y Uber Driver: una sola cuenta, dos experiencias, cada una con su URL y enlazadas entre sí.

- Con dos nombres de host el portal Negocios tiene su propia dirección:
      pawibook.com            -> Pawibook             business.pawibook.com          -> Pawibook Negocios
      localhost:8001          -> Pawibook             business.localhost:8001        -> Pawibook Negocios
  PortalPorHost traduce internamente business.host/anuncios -> /business/anuncios.
- Con un solo nombre (p. ej. el dominio gratis de ngrok) Negocios vive en /business del mismo enlace.

Las cookies son de cada host, así que al saltar de un portal al otro se usa un "pase": un token firmado,
de un solo uso, válido 60 segundos y solo desde la misma IP, que abre la sesión en el otro portal.
"""
import os
import secrets
import threading
import time
from typing import Optional
from urllib.parse import quote, urlsplit

from itsdangerous import BadSignature, URLSafeTimedSerializer
from starlette.responses import RedirectResponse

PREFIJO = "/business"
SUBDOMINIO = "business."
# Rutas que sirven igual en los dos portales (no se traducen a /business/...)
RUTAS_COMPARTIDAS = ("/static/", "/uploads/", "/api/", "/favicon.ico", "/apple-touch-icon", "/robots.txt", "/salud",
                     "/auth/", "/privacidad", "/sw.js", "/manifest.webmanifest")
HOSTS_LOCALES = {"localhost", "127.0.0.1", "[::1]"}
SEGUNDOS_PASE = 60

TUNEL_NEGOCIOS: Optional[str] = None  # enlace de un segundo túnel de ngrok (solo planes pagos), se fija al abrirlo


# =================================================================== hosts

def _sin_puerto(host: str) -> str:
    if host.startswith("["):  # IPv6 entre corchetes
        return host.split("]")[0] + "]"
    return host.split(":")[0]


def _netloc(url: Optional[str]) -> str:
    return urlsplit(url.strip()).netloc.lower() if url and url.strip() else ""


def url_negocios_configurada() -> Optional[str]:
    """Dirección propia de Negocios si la hay (variable de entorno o segundo túnel)."""
    for candidata in (os.getenv("PAWIBOOK_URL_NEGOCIOS"), TUNEL_NEGOCIOS):
        if candidata and candidata.strip():
            return candidata.strip().rstrip("/")
    return None


def es_host_negocios(host: str) -> bool:
    host = (host or "").lower()
    if host and host == _netloc(url_negocios_configurada()):
        return True
    return _sin_puerto(host).startswith(SUBDOMINIO)


def es_ruta_negocios(path: str) -> bool:
    return path == PREFIJO or path.startswith(PREFIJO + "/")


def _cabecera(scope, nombre: bytes) -> str:
    for clave, valor in scope.get("headers") or []:
        if clave == nombre:
            return valor.decode("latin-1")
    return ""


class PortalPorHost:
    """Decide el portal de cada petición y, en el host de Negocios, traduce las rutas a /business/..."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "/")
        host = _cabecera(scope, b"host")
        if host.lower().startswith("www."):
            # www.pawibook.com -> pawibook.com: una sola dirección (mejor para Google y para las cookies)
            consulta = scope.get("query_string", b"").decode("latin-1")
            destino = f"{scope.get('scheme', 'https')}://{host[4:]}{path}" + (f"?{consulta}" if consulta else "")
            codigo = 301 if scope.get("method") in ("GET", "HEAD") else 308
            return await RedirectResponse(destino, status_code=codigo)(scope, receive, send)
        estado = scope.setdefault("state", {})
        estado["ruta_publica"] = path
        if es_host_negocios(host):
            estado["portal"], estado["host_negocios"] = "negocios", True
            if es_ruta_negocios(path):
                if scope.get("method") in ("GET", "HEAD"):
                    # En su propio host Negocios no lleva /business en la URL: se redirige a la dirección limpia.
                    destino = path[len(PREFIJO):] or "/"
                    consulta = scope.get("query_string", b"").decode("latin-1")
                    respuesta = RedirectResponse(destino + (f"?{consulta}" if consulta else ""), status_code=308)
                    return await respuesta(scope, receive, send)
            elif not path.startswith(RUTAS_COMPARTIDAS):
                interna = PREFIJO + path
                scope = dict(scope, path=interna, raw_path=interna.encode("utf-8"))
        else:
            estado["portal"] = "negocios" if es_ruta_negocios(path) else "personas"
            estado["host_negocios"] = False
            base = url_negocios_configurada()
            if base and es_ruta_negocios(path) and scope.get("method") in ("GET", "HEAD"):
                # Si Negocios tiene dirección propia, /business/... del sitio de personas lleva allá.
                destino = base + (path[len(PREFIJO):] or "/")
                consulta = scope.get("query_string", b"").decode("latin-1")
                respuesta = RedirectResponse(destino + (f"?{consulta}" if consulta else ""), status_code=307)
                return await respuesta(scope, receive, send)
        await self.app(scope, receive, send)


# =================================================================== rutas y enlaces

def en_negocios(request) -> bool:
    return getattr(request.state, "portal", "personas") == "negocios"


def con_host_propio(request) -> bool:
    return bool(getattr(request.state, "host_negocios", False))


def rn(request, ruta: str = "/") -> str:
    """Ruta dentro del portal Negocios: "/anuncios" o "/business/anuncios" según tenga host propio."""
    ruta = ruta if ruta.startswith("/") else "/" + ruta
    return ruta if con_host_propio(request) else PREFIJO + ruta


def rp(request, ruta: str = "/") -> str:
    """Ruta dentro del portal en el que está la petición."""
    return rn(request, ruta) if en_negocios(request) else ruta


def _esquema(request) -> str:
    return request.url.scheme or "http"


def base_personas(request) -> str:
    """Dirección del portal de familias vista desde el host actual ("" = el mismo host)."""
    if not con_host_propio(request):
        return ""
    configurada = os.getenv("PAWIBOOK_URL_PUBLICA", "").strip().rstrip("/")
    if configurada:
        return configurada
    host = request.headers.get("host", "")
    if host.lower().startswith(SUBDOMINIO):
        return f"{_esquema(request)}://{host[len(SUBDOMINIO):]}"
    return ""


def base_negocios(request) -> Optional[str]:
    """Dirección propia del portal Negocios, o None si vive en /business del mismo host."""
    configurada = url_negocios_configurada()
    if configurada:
        return configurada
    if con_host_propio(request):
        return ""
    host = request.headers.get("host", "")
    if _sin_puerto(host).lower() in HOSTS_LOCALES:
        puerto = host[len(_sin_puerto(host)):]  # ":8001" o ""
        return f"{_esquema(request)}://{SUBDOMINIO}localhost{puerto}"
    return None


def enlace_ir(request, portal: str, ruta: str = "/") -> str:
    """Enlace que lleva al otro portal conservando la sesión (pasa por /ir/... para emitir el pase)."""
    destino = quote(ruta, safe="/")
    if portal == "negocios":
        return f"/ir/business?a={destino}" if not en_negocios(request) else rn(request, ruta)
    return rn(request, f"/ir/personas?a={destino}") if en_negocios(request) else ruta


# =================================================================== pase entre portales

_firmador: Optional[URLSafeTimedSerializer] = None
_usados: dict = {}
_candado = threading.Lock()


def configurar(clave_secreta: str):
    global _firmador
    _firmador = URLSafeTimedSerializer(clave_secreta, salt="pawibook-pase-entre-portales")


def crear_pase(usuario_id: int, version: int, ip: str, destino: str) -> str:
    return _firmador.dumps({"u": usuario_id, "v": version, "ip": ip, "a": destino,
                            "n": secrets.token_urlsafe(12)})


def canjear_pase(pase: str, ip: str) -> Optional[dict]:
    """Datos del pase si es válido, reciente, de la misma IP y no se usó antes; si no, None."""
    if not pase or len(pase) > 600 or _firmador is None:
        return None
    try:
        datos = _firmador.loads(pase, max_age=SEGUNDOS_PASE)
    except BadSignature:  # incluye SignatureExpired
        return None
    if not isinstance(datos, dict) or datos.get("ip") != ip:
        return None
    ahora = time.time()
    with _candado:
        for nonce in [n for n, vence in _usados.items() if vence < ahora]:
            del _usados[nonce]
        if datos.get("n") in _usados:
            return None
        _usados[datos.get("n")] = ahora + SEGUNDOS_PASE + 5
    return datos
