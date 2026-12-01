"""Pruebas de "Continuar con Google / Facebook" (social.py). No se llama a Google ni a Facebook: sus respuestas
se simulan reemplazando social._pedir.

- Sin claves no hay botones ni rutas.
- El "state" es obligatorio, de un solo uso y solo vale en la misma sesión.
- Solo correos verificados; una cuenta creada con contraseña que entra por primera vez con Google cambia de
  contraseña y cierra sus otras sesiones (nadie que la haya registrado con un correo ajeno conserva acceso).
- Desde Pawibook Negocios se vuelve a Negocios con el pase de un solo uso.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import social  # noqa: E402
import utilidades  # noqa: E402
from models import Base, CuentaSocial, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"
PUBLICA = "http://localhost:8001"  # url_publica() en las pruebas (sin PAWIBOOK_URL_PUBLICA ni túnel)
CLAVES = {"GOOGLE_CLIENT_ID": "id-google", "GOOGLE_CLIENT_SECRET": "secreto-google",
          "FACEBOOK_APP_ID": "id-facebook", "FACEBOOK_APP_SECRET": "secreto-facebook"}


class PruebasSocial(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add(Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com",
                           password_hash=utilidades.hash_password(CLAVE)))
            db.commit()
        ajustar_secuencias()
        self.correos = []
        self.perfil_google = {"sub": "g-123", "email": "nuevo@gmail.com", "email_verified": True, "name": "Nuevo Ruiz"}
        self.perfil_facebook = {"id": "fb-9", "email": "fb@gmail.com", "name": "Fabi Díaz"}
        self.pedidos = []
        self._parches = [
            patch.dict(os.environ, CLAVES),
            patch.object(main.correos, "enviar_en_segundo_plano", side_effect=lambda *a: self.correos.append(a)),
            patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0)),
            patch.object(social, "_pedir", side_effect=self._proveedor_simulado),
        ]
        for p in self._parches:
            p.start()

    def tearDown(self):
        for p in self._parches:
            p.stop()
        engine.dispose()

    def _proveedor_simulado(self, url, datos=None, token=None):
        self.pedidos.append((url, datos))
        if "oauth2.googleapis.com/token" in url:
            return {"access_token": "token-google"}
        if "openidconnect.googleapis.com" in url:
            return dict(self.perfil_google)
        if "graph.facebook.com/oauth/access_token" in url:
            return {"access_token": "token-facebook"}
        if "graph.facebook.com/me" in url:
            return dict(self.perfil_facebook)
        raise AssertionError(f"URL inesperada: {url}")

    def cliente(self, base=PUBLICA):
        c = TestClient(main.app, base_url=base)
        self.addCleanup(c.close)
        return c

    def iniciar(self, c, proveedor="google", portal="personas"):
        r = c.get(f"/auth/{proveedor}?portal={portal}", follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:300])
        return r.headers["location"], parse_qs(urlsplit(r.headers["location"]).query)

    def regresar(self, c, proveedor="google", estado="", codigo="codigo-ok"):
        return c.get(f"/auth/{proveedor}/callback", params={"code": codigo, "state": estado}, follow_redirects=False)

    # ------------------------------------------------------------ configuración
    def test_sin_claves_no_hay_botones_ni_rutas(self):
        with patch.dict(os.environ, {k: "" for k in CLAVES}):
            c = self.cliente()
            self.assertNotIn("Continuar con Google", c.get("/login").text)
            self.assertEqual(c.get("/auth/google", follow_redirects=False).status_code, 404)
        pagina = c.get("/login").text
        self.assertIn("Continuar con Google", pagina)
        self.assertIn("Continuar con Facebook", pagina)

    def test_proveedor_oculto_no_muestra_boton_pero_su_enlace_funciona(self):
        with patch.dict(os.environ, {"PAWIBOOK_OCULTAR_PROVEEDORES": "facebook"}):
            c = self.cliente()
            pagina = c.get("/login").text
            self.assertIn("Continuar con Google", pagina)
            self.assertNotIn("Continuar con Facebook", pagina)
            url, _ = self.iniciar(c, "facebook")
            self.assertTrue(url.startswith("https://www.facebook.com/dialog/oauth"), "el administrador puede probarlo")

    def test_google_recibe_state_pkce_y_la_direccion_publica(self):
        url, q = self.iniciar(self.cliente())
        self.assertTrue(url.startswith("https://accounts.google.com/"))
        self.assertEqual(q["redirect_uri"], [f"{PUBLICA}/auth/google/callback"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertGreaterEqual(len(q["state"][0]), 32)
        self.assertNotIn("secreto-google", url, "el secreto nunca va al navegador")

    def test_desde_otro_host_empieza_en_la_direccion_publica(self):
        r = self.cliente("http://business.localhost:8001").get("/auth/google?portal=negocios", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith(f"{PUBLICA}/auth/google?portal=negocios"))

    # ------------------------------------------------------------ state
    def test_sin_state_valido_no_se_entra(self):
        c = self.cliente()
        self.assertEqual(self.regresar(c, estado="inventado").headers["location"], "/login",
                         "sin haber empezado el flujo no hay state guardado")
        self.iniciar(c)
        self.assertEqual(self.regresar(c, estado="otro-state").headers["location"], "/login")
        self.assertEqual(self.pedidos, [], "con un state inválido ni siquiera se habla con Google")
        with SessionLocal() as db:
            self.assertEqual(db.query(Usuario).count(), 1)

    def test_el_state_de_otra_persona_no_sirve(self):
        _, q = self.iniciar(self.cliente())  # la víctima empezó su inicio de sesión...
        atacante = self.cliente()
        r = self.regresar(atacante, estado=q["state"][0])  # ...y el atacante intenta usar su state
        self.assertEqual(r.headers["location"], "/login")
        self.assertEqual(self.pedidos, [])

    def test_el_state_es_de_un_solo_uso(self):
        c = self.cliente()
        _, q = self.iniciar(c)
        self.assertEqual(self.regresar(c, estado=q["state"][0]).status_code, 303)
        c.post("/logout")
        self.assertEqual(self.regresar(c, estado=q["state"][0]).headers["location"], "/login")

    # ------------------------------------------------------------ cuentas
    def test_cuenta_nueva_con_google(self):
        c = self.cliente()
        _, q = self.iniciar(c)
        r = self.regresar(c, estado=q["state"][0])
        self.assertEqual(r.headers["location"], "/perfil/nuevo?bienvenida=1")
        with SessionLocal() as db:
            u = db.query(Usuario).filter(Usuario.email == "nuevo@gmail.com").one()
            self.assertEqual(u.nombre, "Nuevo Ruiz")
            v = db.query(CuentaSocial).one()
            self.assertEqual((v.usuario_id, v.proveedor, v.sujeto), (u.id, "google", "g-123"))
        canje = next(d for url, d in self.pedidos if d)
        self.assertEqual(canje["code"], "codigo-ok")
        self.assertTrue(canje["code_verifier"], "PKCE: Google recibe el verificador")
        self.assertEqual([x[0] for x in self.correos], ["nuevo@gmail.com"], "correo de bienvenida")
        self.assertEqual(c.get("/cuenta").status_code, 200, "quedó con la sesión iniciada")

    def test_correo_no_verificado_no_entra(self):
        self.perfil_google["email_verified"] = False
        c = self.cliente()
        _, q = self.iniciar(c)
        self.assertEqual(self.regresar(c, estado=q["state"][0]).headers["location"], "/login")
        with SessionLocal() as db:
            self.assertEqual(db.query(Usuario).count(), 1)

    def test_primer_vinculo_con_cuenta_existente_cambia_la_clave_y_cierra_sesiones(self):
        vieja = self.cliente()
        self.assertEqual(vieja.post("/login", data={"email": "ana@gmail.com", "password": CLAVE},
                                    follow_redirects=False).status_code, 303)
        self.perfil_google.update({"sub": "g-ana", "email": "Ana@Gmail.com"})
        c = self.cliente()
        _, q = self.iniciar(c)
        self.assertEqual(self.regresar(c, estado=q["state"][0]).headers["location"], "/")
        self.assertEqual(c.get("/cuenta").status_code, 200)
        self.assertEqual(vieja.get("/cuenta", follow_redirects=False).status_code, 303,
                         "la sesión que existía antes se cerró")
        self.assertEqual(self.cliente().post("/login", data={"email": "ana@gmail.com", "password": CLAVE}
                                             ).status_code, 401, "la contraseña anterior ya no sirve")
        with SessionLocal() as db:
            hash_antes = db.get(Usuario, 1).password_hash
            self.assertEqual(db.query(CuentaSocial).filter(CuentaSocial.usuario_id == 1).count(), 1)
        otra = self.cliente()  # la segunda vez ya no se cambia nada
        _, q = self.iniciar(otra)
        self.regresar(otra, estado=q["state"][0])
        with SessionLocal() as db:
            self.assertEqual(db.get(Usuario, 1).password_hash, hash_antes)
        self.assertEqual(c.get("/cuenta").status_code, 200, "la sesión de Google sigue abierta")

    def test_facebook_con_y_sin_correo(self):
        c = self.cliente()
        url, q = self.iniciar(c, "facebook")
        self.assertTrue(url.startswith("https://www.facebook.com/dialog/oauth"))
        self.assertEqual(self.regresar(c, "facebook", q["state"][0]).headers["location"], "/perfil/nuevo?bienvenida=1")
        perfil = next(url for url, _ in self.pedidos if "graph.facebook.com/me" in url)
        self.assertIn("appsecret_proof=", perfil)
        c.post("/logout")
        self.perfil_facebook = {"id": "fb-sin-correo", "name": "Sin Correo"}
        _, q = self.iniciar(c, "facebook")
        self.assertEqual(self.regresar(c, "facebook", q["state"][0]).headers["location"], "/login")
        with SessionLocal() as db:
            self.assertEqual(db.query(Usuario).count(), 2)

    def test_desde_negocios_se_vuelve_a_negocios(self):
        c = self.cliente()
        _, q = self.iniciar(c, portal="negocios")
        r = self.regresar(c, estado=q["state"][0])
        self.assertTrue(r.headers["location"].startswith("http://business.localhost:8001/entrar?pase="),
                        r.headers["location"])


if __name__ == "__main__":
    unittest.main()
