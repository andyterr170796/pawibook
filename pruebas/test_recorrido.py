"""Pruebas del recorrido guiado (driver.js) del panel de Pawibook Negocios.

- Sale solo la primera vez por cuenta; al terminarlo o cerrarlo se guarda en la cuenta (no se repite en otro equipo).
- «Ver recorrido» (?recorrido=1) lo vuelve a mostrar. Guardarlo exige sesión.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Perfil, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"
DRIVER = "driver.js/1.14.0/driver.js.iife.min.js"


class PruebasRecorrido(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add(Usuario(id=1, nombre="Ana Vet", email="ana@gmail.com", password_hash=utilidades.hash_password(CLAVE)))
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="entidad", handle="vet-ana", nombre="Vet Ana", categoria="veterinaria"),
                Perfil(id=2, usuario_id=1, tipo="entidad", handle="refugio-ana", nombre="Refugio Ana",
                       categoria="refugio"),
            ])
            db.commit()
        ajustar_secuencias()
        self._parche = patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))
        self._parche.start()

    def tearDown(self):
        self._parche.stop()
        engine.dispose()

    def entrar(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        r = c.post("/login", data={"email": "ana@gmail.com", "password": CLAVE}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        return c

    def test_sale_la_primera_vez_y_se_guarda_en_la_cuenta(self):
        c = self.entrar()
        panel = c.get("/business/").text
        self.assertIn(DRIVER, panel)
        self.assertIn("Verifica tu negocio", panel, "sin ✓: el recorrido incluye el paso del RUC")
        self.assertEqual(c.post("/business/recorrido").status_code, 200)
        with SessionLocal() as db:
            self.assertEqual(db.get(Usuario, 1).recorridos, "negocios")
        self.assertNotIn(DRIVER, c.get("/business/").text, "ya visto: no vuelve a salir solo")
        self.assertNotIn(DRIVER, self.entrar().get("/business/").text, "tampoco en otra sesión o equipo")
        self.assertIn(DRIVER, c.get("/business/?recorrido=1").text, "«Ver recorrido» lo muestra otra vez")
        c.post("/business/recorrido")
        with SessionLocal() as db:
            self.assertEqual(db.get(Usuario, 1).recorridos, "negocios", "no se duplica")

    def test_pasos_segun_el_negocio(self):
        c = self.entrar()
        vet = c.get("/business/").text
        self.assertIn('"claves": ["catalogo"]', vet)
        self.assertIn('"claves": ["verificacion"]', vet, "sin ✓: incluye el paso del RUC")
        c.post("/business/activar/2")
        refugio = c.get("/business/?recorrido=1").text
        self.assertIn('"claves": ["adopciones"]', refugio, "los refugios ven Adopciones en vez del catálogo")
        self.assertNotIn('"claves": ["catalogo"]', refugio)
        with SessionLocal() as db:
            db.get(Perfil, 2).verificada = True
            db.commit()
        self.assertNotIn('"claves": ["verificacion"]', c.get("/business/?recorrido=1").text, "verificado: sin ese paso")

    def test_guardar_exige_sesion(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertNotEqual(c.post("/business/recorrido", follow_redirects=False).status_code, 200)
        with SessionLocal() as db:
            self.assertEqual(db.get(Usuario, 1).recorridos, "")


if __name__ == "__main__":
    unittest.main()
