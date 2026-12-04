"""Pruebas de la trivia de mascotas y de la cuenta oficial «Pawibook».

- Trivia: preguntas bien armadas, páginas públicas, «Pregunta del día» en el inicio y compartir el resultado
  (solo con sesión y mascota; el texto lo arma el servidor).
- Cuenta oficial: se crea una sola vez (de la cuenta admin) con sus consejos, que salen en el inicio de todos
  aunque no la sigan; no se borra ni pide RUC.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import json
import os
import re
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import catalogos as cat  # noqa: E402
import main  # noqa: E402
import seed  # noqa: E402
import seguridad  # noqa: E402
import trivia  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Perfil, Publicacion, SessionLocal, Seguimiento, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"


class PruebasPreguntas(unittest.TestCase):
    def test_preguntas_bien_armadas(self):
        for tema, lista in trivia.PREGUNTAS.items():
            self.assertIn(tema, cat.ESPECIES, "cada tema es una especie de Pawibook")
            self.assertIn(tema, trivia.TEMAS)
            self.assertGreaterEqual(len(lista), trivia.PREGUNTAS_POR_RONDA, tema)
            for pregunta, correcta, incorrectas, dato in lista:
                with self.subTest(pregunta=pregunta):
                    self.assertEqual(len(incorrectas), 3)
                    opciones = [correcta] + incorrectas
                    self.assertEqual(len(set(opciones)), 4, "sin opciones repetidas")
                    self.assertTrue(all(o.strip() and len(o) <= 80 for o in opciones))
                    self.assertTrue(pregunta.strip() and dato.strip())
        todas = [x[0] for lista in trivia.PREGUNTAS.values() for x in lista]
        self.assertEqual(len(todas), len(set(todas)), "sin preguntas repetidas")
        self.assertEqual(len(trivia.preguntas("mezcla")), len(todas))

    def test_pregunta_del_dia(self):
        hoy = date(2026, 12, 2)
        q = trivia.pregunta_del_dia("gato", hoy)
        self.assertEqual(q["tema"], "gato")
        self.assertEqual(q, trivia.pregunta_del_dia("gato", hoy), "la misma todo el día")
        self.assertEqual(sorted(q["opciones"]), sorted([q["correcta"]] + q["incorrectas"]))
        self.assertEqual(trivia.pregunta_del_dia("huron", hoy)["tema"], "mezcla", "sin preguntas propias: mezcla")
        self.assertEqual(trivia.pregunta_del_dia(None, hoy)["tema"], "mezcla")


class PruebasTriviaYCuentaOficial(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Admin", email="admin@gmail.com", es_admin=True,
                        password_hash=utilidades.hash_password(CLAVE)),
                Usuario(id=2, nombre="Bea", email="bea@gmail.com", password_hash=utilidades.hash_password(CLAVE)),
                Usuario(id=3, nombre="Sin mascota", email="sin@gmail.com",
                        password_hash=utilidades.hash_password(CLAVE)),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=2, tipo="mascota", handle="mora", nombre="Mora", especie="gato"),
                Perfil(id=2, usuario_id=1, tipo="mascota", handle="toby", nombre="Toby", especie="perro"),
            ])
            db.commit()
        ajustar_secuencias()
        self._parche = patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))
        self._parche.start()

    def tearDown(self):
        self._parche.stop()
        engine.dispose()

    def cliente(self, email=None):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        if email:
            r = c.post("/login", data={"email": email, "password": CLAVE}, follow_redirects=False)
            self.assertEqual(r.status_code, 303)
        return c

    def oficial(self, db):
        return db.query(Perfil).filter(Perfil.oficial.is_(True)).one()

    # ------------------------------------------------------------ trivia

    def test_paginas_publicas(self):
        c = self.cliente()
        r = c.get("/trivia")
        self.assertEqual(r.status_code, 200)
        for t in trivia.TEMAS.values():
            self.assertIn(t[0], r.text)
        r = c.get("/trivia/gato")
        self.assertEqual(r.status_code, 200)
        datos = json.loads(re.search(r'id="datos-trivia">(.*?)</script>', r.text, re.S).group(1))
        self.assertEqual(len(datos["preguntas"]), len(trivia.PREGUNTAS["gato"]))
        self.assertEqual(datos["por_ronda"], trivia.PREGUNTAS_POR_RONDA)
        self.assertIn("Crea tu cuenta", r.text, "sin sesión: invita a registrarse para compartir")
        self.assertNotIn("/trivia/compartir", r.text)
        self.assertEqual(c.get("/trivia/dragon").status_code, 404)

    def test_compartir_resultado(self):
        c = self.cliente("bea@gmail.com")
        self.assertIn('action="/trivia/compartir"', c.get("/trivia/gato").text)
        r = c.post("/trivia/compartir", data={"tema": "gato", "aciertos": "4"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            post = db.query(Publicacion).one()
            self.assertEqual(post.perfil_id, 1, "se publica como la mascota activa")
            self.assertIn("Acerté 4 de 5 en la trivia de gatos", post.texto)
            self.assertIn("/trivia/gato", post.texto)
        for malo in ({"tema": "gato", "aciertos": "9"}, {"tema": "gato", "aciertos": "-1"},
                     {"tema": "dragon", "aciertos": "3"}, {"tema": "gato", "aciertos": "<b>"}):
            with self.subTest(datos=malo):
                self.assertEqual(c.post("/trivia/compartir", data=malo, follow_redirects=False).status_code, 400)
        with SessionLocal() as db:
            self.assertEqual(db.query(Publicacion).count(), 1)

    def test_compartir_exige_sesion_y_mascota(self):
        r = self.cliente().post("/trivia/compartir", data={"tema": "gato", "aciertos": "5"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/login", r.headers["location"])
        c = self.cliente("sin@gmail.com")
        r = c.post("/trivia/compartir", data={"tema": "gato", "aciertos": "5"}, follow_redirects=False)
        self.assertIn("/perfil/nuevo", r.headers["location"])
        with SessionLocal() as db:
            self.assertEqual(db.query(Publicacion).count(), 0)

    def test_pregunta_del_dia_en_el_inicio(self):
        inicio = self.cliente("bea@gmail.com").get("/").text
        q = trivia.pregunta_del_dia("gato")
        self.assertIn("Pregunta del día", inicio)
        self.assertIn(str(utilidades.escape(q["pregunta"])), inicio, "de la especie de la mascota activa")
        self.assertIn('href="/trivia/gato"', inicio)

    # ------------------------------------------------------------ cuenta oficial

    def test_cuenta_oficial_se_crea_una_vez(self):
        self.assertTrue(seed.asegurar_cuenta_oficial("https://pawibook.com"))
        self.assertFalse(seed.asegurar_cuenta_oficial("https://pawibook.com"), "no se repite")
        with SessionLocal() as db:
            pf = self.oficial(db)
            self.assertEqual((pf.handle, pf.nombre, pf.usuario_id, pf.tipo), ("pawibook", "Pawibook", 1, "entidad"))
            posts = db.query(Publicacion).filter(Publicacion.perfil_id == pf.id).order_by(Publicacion.id).all()
            self.assertEqual(len(posts), len(seed.CONSEJOS_OFICIALES))
            self.assertIn("https://pawibook.com/trivia", posts[-1].texto, "el más nuevo invita a la trivia")
            self.assertTrue(all("{url}" not in p.texto for p in posts))
            self.assertTrue(all(len(p.texto) <= 3000 for p in posts), "como las publicaciones normales")
            self.assertEqual(sorted(posts, key=lambda p: p.creado), posts, "las fechas siguen el orden")

    def test_comunicados_oficiales_salen_una_vez(self):
        from datetime import timedelta
        clave, fecha, imagen, _ = seed.COMUNICADOS_OFICIALES[0]
        self.assertEqual(seed.publicar_comunicados("https://pawibook.com", fecha), [], "sin cuenta oficial, nada")
        seed.asegurar_cuenta_oficial("https://pawibook.com")
        self.assertEqual(seed.publicar_comunicados("https://pawibook.com", fecha - timedelta(days=1)), [], "antes no")
        self.assertEqual(seed.publicar_comunicados("https://pawibook.com", fecha), [clave])
        self.assertEqual(seed.publicar_comunicados("https://pawibook.com", fecha), [], "no se repite")
        with SessionLocal() as db:
            pf = self.oficial(db)
            post = db.query(Publicacion).filter(Publicacion.perfil_id == pf.id).order_by(Publicacion.id.desc()).first()
            self.assertEqual(post.imagen, imagen)
            self.assertIn("https://pawibook.com/notificaciones", post.texto)
            self.assertLessEqual(len(post.texto), 3000)
            db.delete(post)  # aunque el admin lo borre, no vuelve a salir
            db.commit()
        self.assertEqual(seed.publicar_comunicados("https://pawibook.com", fecha + timedelta(days=1)), [])
        self.assertTrue(os.path.isfile(os.path.join(utilidades.BASE_DIR, imagen.lstrip("/"))), "la imagen va en la web")
        r = self.cliente("bea@gmail.com").get(imagen)
        self.assertEqual(r.status_code, 200)

    def test_un_comunicado_viejo_no_sale_en_una_base_nueva(self):
        from datetime import timedelta
        seed.asegurar_cuenta_oficial("https://pawibook.com")
        _, fecha, _, _ = seed.COMUNICADOS_OFICIALES[0]
        self.assertEqual(seed.publicar_comunicados("https://pawibook.com",
                                                   fecha + timedelta(days=seed.DIAS_COMUNICADO + 1)), [])

    def test_handle_ocupado(self):
        with SessionLocal() as db:
            db.add(Perfil(usuario_id=2, tipo="mascota", handle="pawibook", nombre="Pawibook", especie="perro"))
            db.commit()
        seed.asegurar_cuenta_oficial("https://pawibook.com")
        with SessionLocal() as db:
            self.assertEqual(self.oficial(db).handle, "pawibook-oficial")

    def test_consejos_en_el_inicio_de_todos(self):
        seed.asegurar_cuenta_oficial("https://pawibook.com")
        c = self.cliente("bea@gmail.com")
        with SessionLocal() as db:
            self.assertFalse(db.query(Seguimiento).count(), "Bea no sigue a nadie")
            ultimo = db.query(Publicacion).order_by(Publicacion.id.desc()).first()
        inicio = c.get("/").text
        self.assertIn(f'id="post-{ultimo.id}"', inicio)
        self.assertNotIn("Descubre en Pawibook", inicio, "salen en su inicio, no como «Descubre»")
        self.assertIn("Cuenta oficial", inicio)
        perfil = c.get("/p/pawibook")
        self.assertEqual(perfil.status_code, 200)
        self.assertIn("Cuenta oficial de Pawibook", perfil.text, "sello propio, no el ✓ del RUC")

    def test_admin_la_maneja_sin_ruc_ni_borrado(self):
        seed.asegurar_cuenta_oficial("https://pawibook.com")
        with SessionLocal() as db:
            pid = self.oficial(db).id
        c = self.cliente("admin@gmail.com")
        c.post(f"/business/activar/{pid}")
        panel = c.get("/business/").text
        self.assertIn("Pawibook", panel)
        self.assertNotIn("Verifica tu negocio", panel, "la cuenta oficial no pide RUC")
        self.assertNotIn("Sin verificar", panel)
        self.assertNotIn(f"/perfil/{pid}/eliminar", c.get(f"/business/perfil/{pid}/editar").text)
        c.post(f"/business/perfil/{pid}/eliminar", data={"confirmar": "Pawibook"})
        with SessionLocal() as db:
            self.assertIsNotNone(db.get(Perfil, pid), "no se puede eliminar")
        admin = c.get("/admin").text
        self.assertIn("Cuenta oficial", admin)
        self.assertIn("Publicar como Pawibook", admin)


if __name__ == "__main__":
    unittest.main()
