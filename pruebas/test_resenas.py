"""Pruebas de las calificaciones de los negocios (1 a 5 estrellas, una por cuenta, respuesta del negocio y
moderación del admin) y de los comentarios de diciembre: saludo neutral («Hola»), registro de familias solo con
mascotas y emprendimientos sin RUC.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import io
import json
import os
import pathlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, RAIZ, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import correos  # noqa: E402
import main  # noqa: E402
import resenas  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Notificacion, Perfil, Resena, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"
HASH = utilidades.hash_password(CLAVE)


class PruebasResenas(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", password_hash=HASH),
                Usuario(id=2, nombre="Carla Díaz", email="carla@gmail.com", password_hash=HASH, perfil_activo_id=4),
                Usuario(id=3, nombre="Beto Ruiz", email="beto@gmail.com", password_hash=HASH, perfil_activo_id=5),
                Usuario(id=4, nombre="Admin", email="admin@gmail.com", password_hash=HASH, es_admin=True),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="entidad", handle="vete-ana", nombre="Vete Ana", categoria="veterinaria",
                       lat=-12.1, lng=-77.03),
                Perfil(id=2, usuario_id=3, tipo="entidad", handle="tienda-beto", nombre="Tienda Beto", categoria="tienda"),
                Perfil(id=3, usuario_id=4, tipo="entidad", handle="pawibook", nombre="Pawibook", categoria="otro",
                       oficial=True),
                Perfil(id=4, usuario_id=2, tipo="mascota", handle="luna", nombre="Luna", especie="gato"),
                Perfil(id=5, usuario_id=3, tipo="mascota", handle="toby", nombre="Toby", especie="perro"),
            ])
            db.commit()
        ajustar_secuencias()
        self._parches = [
            patch.object(main.correos, "enviar_en_segundo_plano", lambda *a: None),
            patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0)),
        ]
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

    def calificar(self, c, estrellas, texto="", handle="vete-ana"):
        return c.post(f"/p/{handle}/resena", data={"estrellas": str(estrellas), "texto": texto},
                      follow_redirects=False)

    def test_calificar_cambiar_y_promedio(self):
        carla, beto = self.entrar("carla@gmail.com"), self.entrar("beto@gmail.com")
        r = self.calificar(carla, 5, "Atendieron a Luna con mucho cariño <b>")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/p/vete-ana#calificaciones"))
        self.calificar(beto, 4)
        self.calificar(carla, 3, "Esta vez demoraron")  # cambia la suya, no agrega otra
        with SessionLocal() as db:
            self.assertEqual(db.query(Resena).count(), 2)
            self.assertEqual(resenas.resumen(db, [1, 2]), {1: (3.5, 2)})
            avisos = db.query(Notificacion).filter(Notificacion.perfil_id == 1).all()
        self.assertEqual(len(avisos), 2, "el negocio recibe un aviso por cada calificación nueva, no por cambios")
        self.assertTrue(all(a.enlace.startswith("/business/resenas#resena-") for a in avisos))
        perfil = TestClient(main.app).get("/p/vete-ana").text  # público
        self.assertIn("3.5", perfil)
        self.assertIn("La familia de Luna", perfil)
        self.assertNotIn("Carla", perfil, "nunca el nombre del dueño")
        self.assertIn("Esta vez demoraron", perfil)
        self.assertNotIn("cariño <b>", perfil)
        self.assertIn('aria-label="3.5 de 5 estrellas"', carla.get("/buscar?tipo=entidad").text)
        marcador = next(x for x in carla.get("/api/mapa").json()["marcadores"] if x["nombre"] == "Vete Ana")
        self.assertEqual(marcador["calificacion"], [3.5, 2])

    def test_lo_que_no_se_puede_calificar(self):
        ana, carla = self.entrar("ana@gmail.com"), self.entrar("carla@gmail.com")
        self.calificar(ana, 5)  # su propio negocio
        self.assertEqual(self.calificar(carla, 5, handle="luna").status_code, 404, "una mascota")
        self.assertEqual(self.calificar(carla, 5, handle="pawibook").status_code, 404, "la cuenta oficial")
        self.calificar(carla, 7)
        self.calificar(carla, 0)
        self.calificar(carla, "cinco")
        sin_sesion = TestClient(main.app).post("/p/vete-ana/resena", data={"estrellas": "5"}, follow_redirects=False)
        self.assertIn("/login", sin_sesion.headers["location"])
        with SessionLocal() as db:
            self.assertEqual(db.query(Resena).count(), 0)
        self.assertNotIn('action="/p/vete-ana/resena"', ana.get("/p/vete-ana").text)
        self.assertNotIn('id="calificaciones"', carla.get("/p/pawibook").text)

    def test_respuesta_del_negocio(self):
        carla = self.entrar("carla@gmail.com")
        self.calificar(carla, 4, "Muy buena atención")
        ana = self.entrar("ana@gmail.com")
        self.assertIn("Muy buena atención", ana.get("/business/resenas").text)
        r = ana.post("/business/resena/1/responder", data={"respuesta": "¡Gracias, Luna!"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("Respuesta de Vete Ana", carla.get("/p/vete-ana").text)
        with SessionLocal() as db:
            self.assertTrue(db.query(Notificacion).filter(Notificacion.perfil_id == 4,
                                                          Notificacion.clave == "resena-respuesta:1").first())
        beto = self.entrar("beto@gmail.com")  # otro negocio
        self.assertEqual(beto.post("/business/resena/1/responder", data={"respuesta": "x"}).status_code, 404)
        ana.post("/business/resena/1/responder", data={"respuesta": ""})
        with SessionLocal() as db:
            self.assertIsNone(db.get(Resena, 1).respuesta)

    def test_borrar_la_propia_o_moderar(self):
        carla, beto = self.entrar("carla@gmail.com"), self.entrar("beto@gmail.com")
        self.calificar(carla, 1, "Opinión ofensiva")
        self.calificar(beto, 5)
        self.assertEqual(beto.post("/resena/1/eliminar").status_code, 404, "no es suya")
        self.assertEqual(self.entrar("ana@gmail.com").post("/resena/1/eliminar").status_code, 404,
                         "el negocio no borra opiniones: responde")
        self.assertEqual(self.entrar("admin@gmail.com").post("/resena/1/eliminar", follow_redirects=False).status_code, 303)
        self.assertEqual(beto.post("/resena/2/eliminar", follow_redirects=False).status_code, 303)
        with SessionLocal() as db:
            self.assertEqual(db.query(Resena).count(), 0)

    # ------------------------------------------------------------ comentarios de diciembre
    def test_saludo_neutral(self):
        textos = [p.read_text(encoding="utf-8") for p in (RAIZ / "templates").rglob("*.html")]
        textos.append((RAIZ / "correos.py").read_text(encoding="utf-8"))
        textos.append((RAIZ / "main.py").read_text(encoding="utf-8"))
        self.assertFalse([t for t in textos if "Bienvenido" in t or "bienvenido a" in t], "«Hola», sin género")
        r = self.entrar("carla@gmail.com").get("/perfil/nuevo?bienvenida=1").text
        self.assertIn("¡Hola, Carla!", r)

    def test_familias_crean_solo_mascotas(self):
        r = self.entrar("carla@gmail.com").get("/perfil/nuevo").text
        self.assertIn("Crea el perfil de tu mascota", r)
        self.assertIn('name="especie"', r, "va directo al formulario de la mascota")
        self.assertNotIn("Perfil de negocio", r)

    def test_un_solo_correo_de_pawibook(self):
        """La web y los correos solo muestran notificaciones@pawibook.com, nunca el correo del administrador."""
        with patch.dict(os.environ, {"PAWIBOOK_ADMIN_EMAIL": "pawibook@outlook.com"}):
            privacidad = TestClient(main.app).get("/privacidad").text
        self.assertIn('href="mailto:notificaciones@pawibook.com"', privacidad)
        self.assertNotIn("outlook.com", privacidad)
        self.assertIn('href="mailto:notificaciones@pawibook.com">Contacto', self.entrar("carla@gmail.com").get("/").text)

        class Respuesta(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with patch.dict(os.environ, {"RESEND_API_KEY": "re_prueba", "RESEND_REPLY_TO": "",
                                     "RESEND_FROM": "Pawibook <notificaciones@pawibook.com>"}),                 patch("urllib.request.urlopen", return_value=Respuesta(b'{"id":"1"}')) as red:
            correos.enviar("persona@gmail.com", *correos.correo_bienvenida("Ana", "https://pawibook.com"))
        cuerpo = json.loads(red.call_args[0][0].data)
        self.assertEqual(cuerpo["reply_to"], "notificaciones@pawibook.com", "las respuestas llegan al buzón de Pawibook")
        self.assertIn("mailto:notificaciones@pawibook.com", cuerpo["html"], "y sale en el pie del correo")

    def test_salir_a_la_vista_en_los_dos_portales(self):
        """«Salir» va directo en la barra de arriba (formulario POST con confirmación), además del menú."""
        familias = self.entrar("carla@gmail.com").get("/buscar").text
        self.assertIn('<form method="post" action="/logout" class="form-en-linea boton-salir"', familias)
        self.assertIn('class="menu-lista"', familias, "la lista de mascotas se desliza sola")
        negocio = self.entrar("ana@gmail.com").get("/business/").text
        self.assertIn('action="/business/logout" class="form-en-linea boton-salir"', negocio)

    def test_eliminar_cuenta_vacio_y_ojo_en_las_contrasenas(self):
        cuenta = self.entrar("carla@gmail.com").get("/cuenta").text
        campo = cuenta[cuenta.index('id="confirmar-eliminar"'):]
        campo = campo[:campo.index(">")]
        self.assertIn('value=""', campo)
        self.assertIn('placeholder="ELIMINAR"', campo)
        self.assertEqual(cuenta.count('autocomplete="username"'), 2,
                         "un usuario oculto en cada formulario: el navegador no escribe el correo en «ELIMINAR»")
        js = (RAIZ / "static" / "js" / "pawibook.js").read_text(encoding="utf-8")
        self.assertIn('input[type=password]:not([data-sin-ojo])', js, "ojo en todos los campos de contraseña")

    def test_modo_oscuro_en_los_dos_portales(self):
        for c, ruta in ((self.entrar("carla@gmail.com"), "/buscar"), (self.entrar("ana@gmail.com"), "/business/")):
            pagina = c.get(ruta).text
            cabeza = pagina[:pagina.index("</head>")]
            self.assertIn('localStorage.getItem("pawibook_tema")', cabeza, "el tema se aplica antes de pintar")
            self.assertLess(cabeza.index("pawibook_tema"), cabeza.index("pawibook.css"))
            for tema in ("claro", "oscuro", "auto"):
                self.assertIn(f'data-tema-elegir="{tema}"', pagina, ruta)
        css = (RAIZ / "static" / "css" / "pawibook.css").read_text(encoding="utf-8")
        self.assertIn(":root[data-oscuro] {", css)
        self.assertNotIn("background: #fff; border-radius: var(--radio)", css, "el menú usa la superficie del tema")

    def test_emprendimiento_sin_ruc(self):
        carla = self.entrar("carla@gmail.com")
        r = carla.post("/business/perfil/nuevo", data={"nombre": "Collares de Carla", "categoria": "emprendimiento"},
                       follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            pf = db.query(Perfil).filter(Perfil.nombre == "Collares de Carla").one()
            self.assertEqual((pf.categoria, pf.ruc, pf.verificada), ("emprendimiento", None, False))
        self.assertIn("no necesitas RUC", TestClient(main.app).get("/business/registro").text)


if __name__ == "__main__":
    unittest.main()
