"""Pruebas de «Familia Pérez» en las mascotas (para distinguir a las que se llaman igual).

- El apellido sale del nombre de la cuenta si no eligió uno; nunca se muestran el nombre completo ni el correo.
- La familia lo cambia o lo quita en Mi cuenta; solo letras; la cuenta demo no lo cambia.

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
from models import Base, Perfil, Publicacion, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"


class PruebasApellido(unittest.TestCase):
    def test_apellido_desde_el_nombre(self):
        casos = {
            "Andrés Campaña": "Campaña", "Juan Carlos Pérez García": "Pérez", "María José Pérez": "Pérez",
            "Andrés Campaña Rojas": "Campaña", "María del Carmen de la Cruz": "de la Cruz", "ana torres": "Torres",
            "Luna": None, "Administrador Pawibook": None, "Vecinos Pawibook (demo)": None, "abc123 xyz9": None,
        }
        for nombre, esperado in casos.items():
            with self.subTest(nombre=nombre):
                self.assertEqual(utilidades.apellido_de(nombre), esperado)

    def test_limpiar_apellido(self):
        self.assertEqual(utilidades.limpiar_apellido("Familia Pérez"), ("Pérez", None))
        self.assertEqual(utilidades.limpiar_apellido("  la familia:  de la Cruz "), ("de la Cruz", None))
        self.assertEqual(utilidades.limpiar_apellido(""), ("", None))
        for malo in ("https://spam.com", "Pérez2", "<b>Pérez</b>", "x" * 41):
            with self.subTest(texto=malo):
                self.assertIsNotNone(utilidades.limpiar_apellido(malo)[1])


class PruebasFamilia(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Andrés Campaña Rojas", email="andres@gmail.com", perfil_activo_id=1,
                        password_hash=utilidades.hash_password(CLAVE)),
                Usuario(id=2, nombre="Bea Torres", email="bea@gmail.com", perfil_activo_id=2,
                        password_hash=utilidades.hash_password(CLAVE)),
                Usuario(id=3, nombre="Cuenta Demo", email="demo@pawibook.demo", perfil_activo_id=4,
                        password_hash=utilidades.hash_password(CLAVE)),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="michi", nombre="Michi", especie="gato"),
                Perfil(id=2, usuario_id=2, tipo="mascota", handle="michi-2", nombre="Michi", especie="gato"),
                Perfil(id=3, usuario_id=1, tipo="entidad", handle="vet-andres", nombre="Vet Andrés",
                       categoria="veterinaria"),
                Perfil(id=4, usuario_id=3, tipo="mascota", handle="rocky", nombre="Rocky", especie="perro"),
            ])
            db.add(Publicacion(perfil_id=1, texto="Hola, soy Michi"))
            db.commit()
        ajustar_secuencias()
        self._parche = patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))
        self._parche.start()

    def tearDown(self):
        self._parche.stop()
        engine.dispose()

    def entrar(self, email):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def test_se_distinguen_las_mascotas_del_mismo_nombre(self):
        c = self.entrar("bea@gmail.com")
        r = c.get("/buscar?q=michi").text
        self.assertIn("Familia Campaña", r)
        self.assertIn("Familia Torres", r)
        perfil = TestClient(main.app).get("/p/michi").text  # público: sin sesión también
        self.assertIn("Familia Campaña", perfil)
        self.assertNotIn("Andrés", perfil, "el nombre completo del dueño no se muestra")
        self.assertNotIn("andres@gmail.com", perfil)
        self.assertNotIn("Rojas", perfil, "solo el primer apellido")
        self.assertIn("Familia Campaña", c.get("/").text, "también en las publicaciones del inicio")

    def test_los_negocios_no_llevan_familia(self):
        r = TestClient(main.app).get("/p/vet-andres").text
        self.assertNotIn("Familia Campaña", r)

    def test_cambiar_y_quitar_el_apellido(self):
        c = self.entrar("andres@gmail.com")
        self.assertIn('value="Campaña"', c.get("/cuenta").text, "propone el que sale del nombre")
        c.post("/cuenta/familia", data={"apellido": "Familia Campaña Rojas"})
        with SessionLocal() as db:
            self.assertEqual(db.get(Usuario, 1).apellido, "Campaña Rojas")
        self.assertIn("Familia Campaña Rojas", c.get("/p/michi").text)
        c.post("/cuenta/familia", data={"apellido": "https://spam.com"})
        with SessionLocal() as db:
            self.assertEqual(db.get(Usuario, 1).apellido, "Campaña Rojas", "lo inválido no se guarda")
        c.post("/cuenta/familia", data={"apellido": ""})
        with SessionLocal() as db:
            self.assertEqual(db.get(Usuario, 1).apellido, "", "vacío = no mostrarlo")
        self.assertNotIn("Familia ", c.get("/p/michi").text)

    def test_exige_sesion_y_la_demo_no_lo_cambia(self):
        r = TestClient(main.app).post("/cuenta/familia", data={"apellido": "Hacker"}, follow_redirects=False)
        self.assertIn("/login", r.headers["location"])
        self.entrar("demo@pawibook.demo").post("/cuenta/familia", data={"apellido": "Hacker"})
        with SessionLocal() as db:
            self.assertIsNone(db.get(Usuario, 3).apellido)
            self.assertIsNone(db.get(Usuario, 1).apellido)


if __name__ == "__main__":
    unittest.main()
