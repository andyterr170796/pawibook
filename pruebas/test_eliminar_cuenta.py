"""Pruebas de «Eliminar mi cuenta» (Mi cuenta).

- Pide escribir ELIMINAR y la contraseña; borra la cuenta, sus perfiles, publicaciones, avisos, seguimientos,
  solicitudes y las fotos del disco; cierra todas las sesiones y avisa por correo.
- La cuenta administradora y las demo no se eliminan desde ahí. Desde otro sitio (otro Origin) no funciona.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import os
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    Base, CuentaSocial, Perfil, Publicacion, ReportePerdido, SessionLocal, Seguimiento, Usuario, engine,
)

CLAVE = "ClaveSegura1"


class PruebasEliminarCuenta(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        os.makedirs(os.path.join(utilidades.UPLOADS_DIR, "posts"), exist_ok=True)
        self.foto = os.path.join(utilidades.UPLOADS_DIR, "posts", "luna-borrar.webp")
        with open(self.foto, "wb") as f:
            f.write(b"foto")
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", perfil_activo_id=1,
                        password_hash=utilidades.hash_password(CLAVE)),
                Usuario(id=2, nombre="Beto Ruiz", email="beto@gmail.com", perfil_activo_id=3,
                        password_hash=utilidades.hash_password(CLAVE)),
                Usuario(id=3, nombre="Admin", email="admin@gmail.com", es_admin=True,
                        password_hash=utilidades.hash_password(CLAVE)),
                Usuario(id=4, nombre="Cuenta Demo", email="demo@pawibook.demo",
                        password_hash=utilidades.hash_password(CLAVE)),
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="perro"),
                Perfil(id=2, usuario_id=1, tipo="entidad", handle="vet-ana", nombre="Vet Ana", categoria="veterinaria"),
                Perfil(id=3, usuario_id=2, tipo="mascota", handle="toby", nombre="Toby", especie="perro"),
            ])
            db.add(Publicacion(perfil_id=1, texto="Hola", imagen="/uploads/posts/luna-borrar.webp"))
            db.add(Publicacion(perfil_id=3, texto="Soy Toby"))
            db.add(Seguimiento(usuario_id=1, perfil_id=3))
            db.add(Seguimiento(usuario_id=2, perfil_id=1))
            db.add(CuentaSocial(usuario_id=1, proveedor="google", sujeto="ana-123", email="ana@gmail.com"))
            db.add(ReportePerdido(usuario_id=1, autor_id=1, mascota_id=1, tipo="perdido", nombre="Luna",
                                  especie="perro", fecha=date.today(), distrito="Miraflores", telefono="999"))
            db.commit()
        ajustar_secuencias()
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

    def entrar(self, email="ana@gmail.com"):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def test_borra_la_cuenta_y_todo_lo_suyo(self):
        otra = self.entrar()  # otra sesión abierta en otro equipo
        c = self.entrar()
        self.assertIn("Eliminar mi cuenta", c.get("/cuenta").text)
        r = c.post("/cuenta/eliminar", data={"confirmar": "eliminar", "password": CLAVE}, follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/"))
        with SessionLocal() as db:
            self.assertIsNone(db.get(Usuario, 1))
            self.assertEqual({p.id for p in db.query(Perfil)}, {3}, "sus mascotas y negocios se borran")
            self.assertEqual([p.perfil_id for p in db.query(Publicacion)], [3])
            self.assertEqual(db.query(Seguimiento).count(), 0, "a quién seguía y quién la seguía")
            self.assertEqual(db.query(ReportePerdido).count(), 0)
            self.assertEqual(db.query(CuentaSocial).count(), 0)
            self.assertIsNotNone(db.get(Usuario, 2), "las demás cuentas no se tocan")
        self.assertFalse(os.path.exists(self.foto), "las fotos se borran del disco")
        for cliente in (c, otra):
            self.assertIn("/login", cliente.get("/cuenta", follow_redirects=False).headers["location"])
        self.assertEqual(self.correos[-1][0], "ana@gmail.com")
        self.assertIn("se eliminó", self.correos[-1][1])
        self.assertEqual(TestClient(main.app).get("/p/luna").status_code, 404)

    def test_pide_confirmar_y_la_contrasena(self):
        c = self.entrar()
        r = c.post("/cuenta/eliminar", data={"confirmar": "si", "password": CLAVE})
        self.assertIn("Escribe ELIMINAR", r.text)
        r = c.post("/cuenta/eliminar", data={"confirmar": "ELIMINAR", "password": "OtraClave99"})
        self.assertIn("contraseña no es correcta", r.text)
        with SessionLocal() as db:
            self.assertIsNotNone(db.get(Usuario, 1))

    def test_admin_y_demo_no_se_eliminan(self):
        r = self.entrar("admin@gmail.com").post("/cuenta/eliminar", data={"confirmar": "ELIMINAR", "password": CLAVE})
        self.assertEqual(r.status_code, 403)
        demo = TestClient(main.app)
        self.addCleanup(demo.close)
        demo.post("/login/demo")
        r = demo.post("/cuenta/eliminar", data={"confirmar": "ELIMINAR", "password": CLAVE})
        self.assertEqual(r.status_code, 403)
        with SessionLocal() as db:
            self.assertIsNotNone(db.get(Usuario, 3))
            self.assertIsNotNone(db.get(Usuario, 4))

    def test_no_se_puede_desde_otro_sitio(self):
        c = self.entrar()
        r = c.post("/cuenta/eliminar", data={"confirmar": "ELIMINAR", "password": CLAVE},
                   headers={"Origin": "https://sitio-malicioso.example"})
        self.assertEqual(r.status_code, 403)
        with SessionLocal() as db:
            self.assertIsNotNone(db.get(Usuario, 1))


if __name__ == "__main__":
    unittest.main()
