"""Pruebas de Pawibook fuera de Lima: el formulario no trae «Lima» escrito, la ciudad se guarda bien escrita y
el mapa de quien no marcó su punto se centra en su ciudad.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import catalogos as cat  # noqa: E402
import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Perfil, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"


class PruebasFueraDeLima(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add(Usuario(id=1, nombre="Rosa Quispe", email="rosa@gmail.com",
                           password_hash=utilidades.hash_password(CLAVE)))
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
        self.assertEqual(c.post("/login", data={"email": "rosa@gmail.com", "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def test_ciudades_conocidas(self):
        self.assertEqual(main.ciudad_conocida("chiclayo"), "Chiclayo")
        self.assertEqual(main.ciudad_conocida("  FERRENAFE "), "Ferreñafe")
        self.assertIsNone(main.ciudad_conocida("Pueblo Inventado"))
        self.assertEqual(main.centro_de_ciudad("Arequipa"), list(cat.CIUDADES_PERU["Arequipa"]))
        for nombre, (lat, lng) in cat.CIUDADES_PERU.items():
            with self.subTest(ciudad=nombre):  # dentro del Perú
                self.assertTrue(-18.4 < lat < 0 and -81.4 < lng < -68.6)

    def test_perfil_en_chiclayo(self):
        c = self.entrar()
        formulario = c.get("/perfil/nuevo?tipo=mascota").text
        self.assertNotIn('name="ciudad" list="lista-ciudades" maxlength="120" value="Lima"', formulario)
        self.assertIn('placeholder="Ej. Lima, Chiclayo, Arequipa"', formulario)
        r = c.post("/perfil/nuevo", data={"nombre": "Canelita", "especie": "perro", "pais": "Perú",
                                          "ciudad": "chiclayo", "distrito": "La Victoria"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:300])
        with SessionLocal() as db:
            pf = db.query(Perfil).filter(Perfil.nombre == "Canelita").one()
            self.assertEqual((pf.ciudad, pf.distrito, pf.lat), ("Chiclayo", "La Victoria", None))
        centro = c.get("/api/mapa").json()["centro"]
        self.assertEqual(centro, list(cat.CIUDADES_PERU["Chiclayo"]), "su mapa abre en Chiclayo, no en Lima")


if __name__ == "__main__":
    unittest.main()
