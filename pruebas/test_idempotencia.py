"""Pruebas de idempotencia (un formulario enviado dos veces crea una sola cosa), de los perfiles repetidos en /admin y
del inicio como en Facebook (publicaciones de quienes no sigues y las ya vistas, más abajo).

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    AgendaCitas, Base, Cita, Perfil, Publicacion, ReportePerdido, SessionLocal, Seguimiento, Usuario,
    VistaPublicacion, engine,
)

CLAVE = "ClaveSegura1"
HASH = utilidades.hash_password(CLAVE)


class Base_(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", password_hash=HASH, perfil_activo_id=1),
                Usuario(id=2, nombre="Beto Ruiz", email="beto@gmail.com", password_hash=HASH, perfil_activo_id=2),
                Usuario(id=3, nombre="Carla Díaz", email="carla@gmail.com", password_hash=HASH, perfil_activo_id=3),
                Usuario(id=4, nombre="Admin", email="admin@gmail.com", password_hash=HASH, es_admin=True),
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="gato",
                       distrito="Miraflores"),
                Perfil(id=2, usuario_id=2, tipo="mascota", handle="toby", nombre="Toby", especie="perro"),
                Perfil(id=3, usuario_id=3, tipo="mascota", handle="kira", nombre="Kira", especie="gato",
                       distrito="Miraflores"),
            ])
            db.commit()
        ajustar_secuencias()
        self._parches = [patch.object(main.correos, "enviar_en_segundo_plano", lambda *a: None),
                         patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))]
        for p in self._parches:
            p.start()

    def tearDown(self):
        for p in self._parches:
            p.stop()
        engine.dispose()

    def entrar(self, email):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c


class PruebasIdempotencia(Base_):
    def test_doble_toque_en_crear_perfil(self):
        ana = self.entrar("ana@gmail.com")
        form = ana.get("/perfil/nuevo").text
        self.assertIn('name="clave_envio"', form)
        datos = {"nombre": "Michi", "especie": "gato", "clave_envio": "clave-unica-123"}
        uno = ana.post("/perfil/nuevo", data=datos, follow_redirects=False)
        dos = ana.post("/perfil/nuevo", data=datos, follow_redirects=False)
        self.assertEqual(uno.headers["location"], dos.headers["location"], "el segundo vuelve al mismo perfil")
        with SessionLocal() as db:
            self.assertEqual(db.query(Perfil).filter(Perfil.nombre == "Michi").count(), 1)
        # Con otra clave (otro formulario) sí se crea otro
        ana.post("/perfil/nuevo", data=dict(datos, clave_envio="otra-clave"))
        with SessionLocal() as db:
            self.assertEqual(db.query(Perfil).filter(Perfil.nombre == "Michi").count(), 2)

    def test_un_error_libera_la_clave(self):
        ana = self.entrar("ana@gmail.com")
        malo = ana.post("/perfil/nuevo", data={"nombre": "", "especie": "gato", "clave_envio": "k1"})
        self.assertEqual(malo.status_code, 200, "vuelve el formulario con el error")
        ana.post("/perfil/nuevo", data={"nombre": "Nieve", "especie": "gato", "clave_envio": "k1"})
        with SessionLocal() as db:
            self.assertEqual(db.query(Perfil).filter(Perfil.nombre == "Nieve").count(), 1)

    def test_doble_toque_en_negocio_publicacion_aviso_y_cita(self):
        ana = self.entrar("ana@gmail.com")
        for _ in range(2):
            ana.post("/business/perfil/nuevo", data={"nombre": "Vete Ana", "categoria": "veterinaria",
                                                     "clave_envio": "neg-1"})
            ana.post("/publicar", data={"texto": "Hola a todos", "clave_envio": "pub-1"})
            ana.post("/perdidos/nuevo", data={"tipo": "perdido", "nombre": "Luna", "especie": "gato",
                                              "distrito": "Miraflores", "telefono": "999 111 222", "clave_envio": "avi-1"})
        with SessionLocal() as db:
            self.assertEqual(db.query(Perfil).filter(Perfil.nombre == "Vete Ana").count(), 1)
            self.assertEqual(db.query(Publicacion).filter(Publicacion.texto == "Hola a todos").count(), 1)
            self.assertEqual(db.query(ReportePerdido).count(), 1)
            vete = db.query(Perfil).filter(Perfil.nombre == "Vete Ana").one()
            db.add(AgendaCitas(perfil_id=vete.id, activa=True, duracion=30, cupos=5,
                               horario='{"0":{"am":["09:00","12:00"]},"1":{"am":["09:00","12:00"]},'
                                       '"2":{"am":["09:00","12:00"]},"3":{"am":["09:00","12:00"]},'
                                       '"4":{"am":["09:00","12:00"]},"5":{"am":["09:00","12:00"]},'
                                       '"6":{"am":["09:00","12:00"]}}', servicios="Consulta"))
            db.commit()
            handle = vete.handle
        dia = (datetime.now() + timedelta(days=2)).date().isoformat()
        beto = self.entrar("beto@gmail.com")
        datos = {"servicio": "Consulta", "turno": f"{dia}T10:00", "telefono": "999 888 777", "clave_envio": "cita-1"}
        uno = beto.post(f"/p/{handle}/cita", data=datos, follow_redirects=False)
        dos = beto.post(f"/p/{handle}/cita", data=datos, follow_redirects=False)
        self.assertEqual((uno.status_code, dos.status_code), (303, 303))
        self.assertEqual(uno.headers["location"], dos.headers["location"])
        with SessionLocal() as db:
            self.assertEqual(db.query(Cita).count(), 1)

    def test_la_clave_de_otro_no_sirve(self):
        ana, beto = self.entrar("ana@gmail.com"), self.entrar("beto@gmail.com")
        ana.post("/perfil/nuevo", data={"nombre": "Michi", "especie": "gato", "clave_envio": "compartida"})
        r = beto.post("/perfil/nuevo", data={"nombre": "Rex", "especie": "perro", "clave_envio": "compartida"},
                      follow_redirects=False)
        self.assertEqual(r.headers["location"], "/", "no lleva al perfil de otra cuenta")

    def test_admin_ve_y_borra_los_repetidos_vacios(self):
        with SessionLocal() as db:
            db.add_all([Perfil(id=10, usuario_id=1, tipo="mascota", handle="luna-2", nombre="luna", especie="gato"),
                        Perfil(id=11, usuario_id=2, tipo="mascota", handle="toby-2", nombre="Toby", especie="perro"),
                        Publicacion(perfil_id=11, texto="Soy el segundo Toby")])
            db.commit()
        admin = self.entrar("admin@gmail.com")
        pagina = admin.get("/admin").text
        self.assertIn('id="repetidos"', pagina)
        self.assertIn("/admin/perfil/10/repetido/eliminar", pagina, "Luna repetida y vacía: se puede borrar")
        self.assertNotIn("/admin/perfil/11/repetido/eliminar", pagina, "el Toby con publicaciones se queda")
        self.assertEqual(self.entrar("ana@gmail.com").post("/admin/perfil/10/repetido/eliminar").status_code, 404)
        admin.post("/admin/perfil/11/repetido/eliminar")
        admin.post("/admin/perfil/10/repetido/eliminar")
        with SessionLocal() as db:
            self.assertIsNone(db.get(Perfil, 10))
            self.assertIsNotNone(db.get(Perfil, 11))
            self.assertIsNotNone(db.get(Perfil, 1), "el original se queda")


class PruebasInicio(Base_):
    def publicar(self, perfil_id, texto, horas_atras):
        with SessionLocal() as db:
            p = Publicacion(perfil_id=perfil_id, texto=texto, creado=datetime.now() - timedelta(hours=horas_atras))
            db.add(p)
            db.commit()
            return p.id

    def test_salen_publicaciones_de_quienes_no_sigues(self):
        self.publicar(2, "Toby en el parque", 3)
        self.publicar(3, "Kira tomando sol", 5)
        inicio = self.entrar("ana@gmail.com").get("/").text  # Ana no sigue a nadie
        self.assertIn("Toby en el parque", inicio)
        self.assertIn("Kira tomando sol", inicio)
        self.assertIn("Sugerido para ti", inicio)
        self.assertIn("cerca de ti, en Miraflores", inicio, "Kira es de su distrito")
        self.assertIn('data-seguir="2"', inicio, "con botón para seguir")

    def test_lo_que_ya_viste_baja(self):
        with SessionLocal() as db:
            db.add(Seguimiento(usuario_id=1, perfil_id=2))
            db.commit()
        vieja = self.publicar(2, "Publicación vieja", 6)
        nueva = self.publicar(2, "Publicación nueva", 1)
        ana = self.entrar("ana@gmail.com")
        texto = ana.get("/").text
        self.assertLess(texto.index("Publicación nueva"), texto.index("Publicación vieja"), "primero lo más nuevo")
        with SessionLocal() as db:  # las dos quedaron vistas; la nueva la vio hace un rato, la vieja no
            db.query(VistaPublicacion).filter(VistaPublicacion.publicacion_id == vieja).delete()
            db.query(VistaPublicacion).filter(VistaPublicacion.publicacion_id == nueva).update(
                {"primera_vez": datetime.now() - timedelta(minutes=30)})
            db.commit()
        texto = ana.get("/").text
        self.assertLess(texto.index("Publicación vieja"), texto.index("Publicación nueva"),
                        "la que no había visto pasa adelante")

    def test_paginas_sin_repetir(self):
        for i in range(25):
            self.publicar(2, f"Post número {i:02d}", i)
        ana = self.entrar("ana@gmail.com")
        uno = ana.get("/").text
        self.assertEqual(uno.count('class="card publicacion"'), 20)
        siguiente = uno[uno.index('href="/?pagina=2'):].split('"')[1].replace("&amp;", "&")
        dos = ana.get(siguiente).text
        self.assertEqual(dos.count('class="card publicacion"'), 5)
        vistos = {f"Post número {i:02d}" for i in range(25) if f"Post número {i:02d}" in uno}
        self.assertFalse({f"Post número {i:02d}" for i in range(25) if f"Post número {i:02d}" in dos} & vistos)


if __name__ == "__main__":
    unittest.main()
