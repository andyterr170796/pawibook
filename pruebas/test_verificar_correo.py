"""Pruebas de la confirmación del correo al registrarse.

- Registrarse con contraseña crea la cuenta sin confirmar: no se entra hasta abrir el enlace del correo.
- El enlace va firmado, vence y solo abre la sesión una vez; uno alterado o vencido no sirve.
- Se rechazan correos temporales y se avisa de errores de tipeo.
- Una sesión de una cuenta sin confirmar deja de valer; restablecer la contraseña y Google/Facebook confirman.
- La migración pide confirmar a las cuentas viejas creadas con contraseña (no al admin, demo ni redes sociales).

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import migrar_bd  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, CuentaSocial, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"
DATOS = {"nombre": "Caro Ruiz", "email": "caro@gmail.com", "password": CLAVE, "password2": CLAVE}


class PruebasConfirmarCorreo(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        self.correos = []
        self._parches = [
            patch.object(main.correos, "enviar_en_segundo_plano", side_effect=lambda *a: self.correos.append(a)),
            patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0)),
        ]
        for p in self._parches:
            p.start()

    def tearDown(self):
        for p in self._parches:
            p.stop()
        engine.dispose()

    def cliente(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        return c

    def registrar(self, c=None, **cambios):
        c = c or self.cliente()
        return c, c.post("/registro", data={**DATOS, **cambios}, follow_redirects=False)

    def enlace(self, i=-1):
        return re.search(r"(/verificar\?token=\S+)", self.correos[i][3]).group(1)

    def usuario(self, email="caro@gmail.com"):
        with SessionLocal() as db:
            return db.query(Usuario).filter(Usuario.email == email).first()

    def entrar(self, c, email="caro@gmail.com"):
        return c.post("/login", data={"email": email, "password": CLAVE}, follow_redirects=False)

    def test_no_entra_hasta_confirmar(self):
        c, r = self.registrar()
        self.assertEqual(r.headers["location"], "/verificar/pendiente")
        self.assertIn("caro@gmail.com", c.get("/verificar/pendiente").text)
        self.assertFalse(self.usuario().correo_verificado)
        self.assertIn("/login", c.get("/perfil/nuevo", follow_redirects=False).headers["location"], "sin sesión")
        for _ in range(2):
            r = self.entrar(self.cliente())
            self.assertEqual(r.status_code, 403)
            self.assertIn("aún no está confirmado", r.text)
        self.assertEqual(len(self.correos), 1, "un solo correo: entrar sin confirmar no manda otro enlace")

    def test_cuenta_vieja_recibe_el_enlace_al_entrar_una_vez(self):
        from datetime import datetime, timedelta
        with SessionLocal() as db:  # como las que dejó sin confirmar la migración: nunca recibieron un enlace
            db.add(Usuario(nombre="Vieja", email="vieja@gmail.com", correo_verificado=False,
                           password_hash=utilidades.hash_password(CLAVE)))
            db.commit()
        for _ in range(3):
            self.assertEqual(self.entrar(self.cliente(), "vieja@gmail.com").status_code, 403)
        self.assertEqual(len(self.correos), 1, "la primera vez sí lo recibe, después ya no")
        with SessionLocal() as db:  # el enlace venció: al entrar recibe uno nuevo
            u = db.query(Usuario).filter(Usuario.email == "vieja@gmail.com").one()
            u.verificacion_enviada = datetime.now() - timedelta(hours=main.HORAS_VERIFICACION + 1)
            db.commit()
        self.entrar(self.cliente(), "vieja@gmail.com")
        self.assertEqual(len(self.correos), 2)

    def test_el_enlace_activa_la_cuenta_una_sola_vez(self):
        self.registrar()
        enlace = self.enlace()
        self.assertTrue(enlace.startswith("/verificar?token="))
        import base64
        carga = enlace.split("=", 1)[1].split(".")[0]
        self.assertNotIn(b"caro", base64.urlsafe_b64decode(carga + "=" * (-len(carga) % 4)), "sin el correo legible")
        c = self.cliente()
        r = c.get(enlace, follow_redirects=False)
        self.assertEqual(r.headers["location"], "/perfil/nuevo?bienvenida=1")
        self.assertEqual(r.headers.get("referrer-policy"), "same-origin", "el token no se filtra a otros sitios")
        self.assertTrue(self.usuario().correo_verificado)
        self.assertEqual(c.get("/perfil/nuevo").status_code, 200, "queda con la sesión abierta")
        otro = self.cliente()
        r = otro.get(enlace, follow_redirects=False)
        self.assertEqual(r.headers["location"], "/login", "la segunda vez ya no abre la sesión")
        self.assertIn("/login", otro.get("/perfil/nuevo", follow_redirects=False).headers["location"])
        self.assertEqual(self.entrar(self.cliente()).status_code, 303, "ya entra con su contraseña")

    def test_enlace_alterado_o_vencido(self):
        self.registrar()
        enlace = self.enlace()
        c = self.cliente()
        self.assertEqual(c.get(enlace[:-3] + "abc").status_code, 400)
        falso = main.FIRMA_CORREO.dumps({"u": self.usuario().id, "h": main.huella_correo("otro@gmail.com"),
                                         "p": "personas"})
        self.assertEqual(c.get(f"/verificar?token={falso}").status_code, 400, "el correo debe coincidir")
        with patch.object(main, "HORAS_VERIFICACION", -1):
            self.assertEqual(c.get(enlace).status_code, 400, "vencido")
        self.assertFalse(self.usuario().correo_verificado)

    def test_correos_temporales_y_errores_de_tipeo(self):
        _, r = self.registrar(email="alguien@mailinator.com")
        self.assertIn("correos temporales", r.text)
        _, r = self.registrar(email="caro@gmial.com")
        self.assertIn("caro@gmail.com", r.text, "sugiere el dominio correcto")
        _, r = self.registrar(email="caro@empresa.test")
        self.assertIn("correo real", r.text)
        self.assertEqual(self.correos, [])
        self.assertIsNone(self.usuario("alguien@mailinator.com"))

    def test_reenviar_no_delata_cuentas_y_tiene_limite(self):
        c = self.cliente()
        r = c.post("/verificar/reenviar", data={"email": "nadie@gmail.com"})
        self.assertIn("Si hay una cuenta pendiente", r.text)
        self.assertEqual(self.correos, [], "sin cuenta no se envía nada (y la respuesta es la misma)")
        self.registrar()
        for _ in range(4):
            c.post("/verificar/reenviar", data={"email": "caro@gmail.com"})
        self.assertEqual(len(self.correos), 3, "máximo 3 enlaces por hora por cuenta (contando el del registro)")

    def test_sesion_de_cuenta_sin_confirmar_deja_de_valer(self):
        with SessionLocal() as db:
            db.add(Usuario(nombre="Caro", email="caro@gmail.com", password_hash=utilidades.hash_password(CLAVE)))
            db.commit()
        c = self.cliente()
        self.assertEqual(self.entrar(c).status_code, 303)
        self.assertEqual(c.get("/perfil/nuevo").status_code, 200)
        with SessionLocal() as db:
            db.query(Usuario).update({"correo_verificado": False})
            db.commit()
        self.assertIn("/login", c.get("/perfil/nuevo", follow_redirects=False).headers["location"])

    def test_restablecer_la_contrasena_confirma_el_correo(self):
        self.registrar()
        c = self.cliente()
        c.post("/recuperar", data={"email": "caro@gmail.com"})
        token = re.search(r"/restablecer\?token=(\S+)", self.correos[-1][3]).group(1)
        r = c.post("/restablecer", data={"token": token, "password": "OtraClave22", "password2": "OtraClave22"},
                   follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(self.usuario().correo_verificado)

    def test_la_migracion_pide_confirmar_a_las_cuentas_viejas(self):
        with SessionLocal() as db:
            for i, (email, admin) in enumerate([("vieja@gmail.com", False), ("admin@gmail.com", True),
                                                ("demo@pawibook.demo", False), ("social@gmail.com", False)], 1):
                db.add(Usuario(id=i, nombre="X", email=email, es_admin=admin, password_hash="x"))
            db.add(CuentaSocial(usuario_id=4, proveedor="google", sujeto="123", email="social@gmail.com"))
            db.commit()
        with engine.begin() as con:
            self.assertEqual(migrar_bd.pedir_confirmacion(con), 1)
        with SessionLocal() as db:
            estado = {u.email: u.correo_verificado for u in db.query(Usuario)}
        self.assertEqual(estado, {"vieja@gmail.com": False, "admin@gmail.com": True,
                                  "demo@pawibook.demo": True, "social@gmail.com": True})


if __name__ == "__main__":
    unittest.main()
