"""Pruebas de las historias (fotos de 24 horas arriba del inicio) y del corazón en los comentarios.

- Corazón en comentarios: se da y se quita, avisa una sola vez al autor y se borra con el comentario. El negocio
  puede darlo en los comentarios de SUS publicaciones (no en las de otros ni en sus propias respuestas).
- Historias: las ven quienes siguen al perfil (y su dueño); las vistas propias no cuentan; el corazón avisa una
  vez; solo quien la publicó ve quiénes la vieron; al vencer desaparecen con su foto; nadie borra las de otro.
- El texto de una historia viaja como JSON dentro de la página: no puede cerrar el <script> ni inyectar código.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import io
import json
import os
import re
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    Base, Comentario, Historia, MeGustaComentario, Notificacion, Perfil, Publicacion, SessionLocal, Seguimiento,
    Usuario, VistaHistoria, engine,
)

CLAVE = "ClaveSegura1"
HASH_CLAVE = utilidades.hash_password(CLAVE)


def imagen_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (60, 100), (1, 58, 111)).save(buf, "PNG")
    return buf.getvalue()


def datos_visor(html: str) -> list:
    m = re.search(r'<script type="application/json" id="datos-historias">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else []


class Escenario(unittest.TestCase):
    """Ana tiene a Luna (1), Beto a Toby (2, sigue a Luna), Carla la Vet Carla (3) y Dani a Rex (4, no sigue a nadie).

    Vet Carla tiene una publicación (1) con un comentario de Luna (1) y una respuesta suya (2)."""

    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        main._limpieza_historias["ultima"] = 0.0
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana", email="ana@gmail.com", password_hash=HASH_CLAVE, perfil_activo_id=1),
                Usuario(id=2, nombre="Beto", email="beto@gmail.com", password_hash=HASH_CLAVE, perfil_activo_id=2),
                Usuario(id=3, nombre="Carla", email="carla@gmail.com", password_hash=HASH_CLAVE),
                Usuario(id=4, nombre="Dani", email="dani@gmail.com", password_hash=HASH_CLAVE, perfil_activo_id=4),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="perro"),
                Perfil(id=2, usuario_id=2, tipo="mascota", handle="toby", nombre="Toby", especie="gato"),
                Perfil(id=3, usuario_id=3, tipo="entidad", handle="vet-carla", nombre="Vet Carla",
                       categoria="veterinaria"),
                Perfil(id=4, usuario_id=4, tipo="mascota", handle="rex", nombre="Rex", especie="perro"),
            ])
            db.add(Seguimiento(usuario_id=2, perfil_id=1))  # la cuenta de Beto sigue a Luna
            db.add(Publicacion(id=1, perfil_id=3, texto="Campaña de vacunación"))
            db.add_all([Comentario(id=1, publicacion_id=1, perfil_id=1, texto="¡Ahí estaremos!"),
                        Comentario(id=2, publicacion_id=1, perfil_id=3, texto="¡Los esperamos!")])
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
        r = c.post("/login", data={"email": email, "password": CLAVE}, follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:300])
        return c

    def subir(self, c, texto="", ruta="/historias", contenido=None):
        return c.post(ruta, data={"texto": texto}, follow_redirects=False,
                      files={"imagen": ("foto.png", contenido or imagen_png(), "image/png")})

    def historia_directa(self, perfil_id=1, horas_restantes=20, archivo=True):
        """Crea una historia en la base (con su archivo) sin pasar por la web."""
        imagen = f"/uploads/historias/prueba-{perfil_id}-{horas_restantes}.webp"
        if archivo:
            carpeta = os.path.join(utilidades.UPLOADS_DIR, "historias")
            os.makedirs(carpeta, exist_ok=True)
            with open(os.path.join(carpeta, os.path.basename(imagen)), "wb") as f:
                f.write(b"x")
        ahora = datetime.now()
        with SessionLocal() as db:
            h = Historia(perfil_id=perfil_id, imagen=imagen, texto="", creado=ahora - timedelta(hours=1),
                         expira=ahora + timedelta(hours=horas_restantes))
            db.add(h)
            db.commit()
            return h.id, imagen

    @staticmethod
    def existe(ruta_publica):
        return os.path.isfile(os.path.join(utilidades.UPLOADS_DIR, ruta_publica[len("/uploads/"):]))

    def avisos(self, perfil_id):
        with SessionLocal() as db:
            return [n.texto for n in db.query(Notificacion).filter(Notificacion.perfil_id == perfil_id)]


class PruebasCorazonComentarios(Escenario):
    def test_dar_y_quitar_corazon_avisa_una_sola_vez(self):
        toby = self.entrar("beto@gmail.com")
        r = toby.post("/api/comentario/1/corazon")
        self.assertEqual(r.json(), {"corazon": True, "total": 1})
        self.assertEqual(toby.post("/api/comentario/1/corazon").json(), {"corazon": False, "total": 0})
        self.assertEqual(toby.post("/api/comentario/1/corazon").json()["corazon"], True)
        avisos = self.avisos(1)
        self.assertEqual(len(avisos), 1, "quitar y volver a dar no repite el aviso")
        self.assertIn("A Toby le encantó tu comentario", avisos[0])
        self.assertEqual(toby.post("/api/comentario/999/corazon").status_code, 404)

    def test_sin_sesion_no_hay_corazon(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/api/comentario/1/corazon").status_code, 401)

    def test_el_corazon_se_ve_en_el_perfil_y_se_borra_con_el_comentario(self):
        toby = self.entrar("beto@gmail.com")
        toby.post("/api/comentario/1/corazon")
        pagina = toby.get("/p/vet-carla").text
        self.assertIn('data-corazon-comentario="1"', pagina)
        self.assertRegex(pagina, r'class="corazon-coment activa" data-corazon-comentario="1" aria-pressed="true"')
        self.entrar("ana@gmail.com").post("/api/comentario/1/eliminar")
        with SessionLocal() as db:
            self.assertEqual(db.query(MeGustaComentario).count(), 0)

    def test_el_negocio_da_corazon_solo_en_sus_publicaciones(self):
        carla = self.entrar("carla@gmail.com")
        r = carla.post("/business/comentario/1/corazon", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/publicaciones#post-1", r.headers["location"])
        with SessionLocal() as db:
            self.assertEqual([(x.comentario_id, x.perfil_id) for x in db.query(MeGustaComentario)], [(1, 3)])
        self.assertIn("A Vet Carla le encantó tu comentario", self.avisos(1)[0])
        self.assertIn('aria-pressed="true"', carla.get("/business/publicaciones").text)
        self.assertEqual(carla.post("/business/comentario/2/corazon").status_code, 404, "su propia respuesta no")
        beto = self.entrar("beto@gmail.com")
        self.assertEqual(beto.post("/business/comentario/1/corazon").status_code, 404, "no es su publicación")


class PruebasHistorias(Escenario):
    # ------------------------------------------------------------ publicar y ver
    def test_publicar_y_verla_en_el_inicio_de_quien_sigue(self):
        ana = self.entrar("ana@gmail.com")
        r = self.subir(ana, "  Día de   playa  ")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/"))
        with SessionLocal() as db:
            h = db.query(Historia).one()
            self.assertEqual(h.texto, "Día de playa")
            self.assertTrue(h.imagen.startswith("/uploads/historias/") and h.imagen.endswith(".webp"))
            self.assertAlmostEqual((h.expira - h.creado).total_seconds(), 24 * 3600, delta=1)
        self.assertTrue(self.existe(h.imagen))

        toby = self.entrar("beto@gmail.com").get("/").text
        self.assertIn('data-ver-historias="1"', toby)
        grupos = datos_visor(toby)
        self.assertEqual([g["nombre"] for g in grupos], ["Luna"])
        self.assertEqual(grupos[0]["historias"][0]["texto"], "Día de playa")
        self.assertNotIn("vieron", grupos[0]["historias"][0], "solo quien la publicó ve quiénes la vieron")

        rex = self.entrar("dani@gmail.com").get("/").text
        self.assertNotIn('data-ver-historias="1"', rex, "Rex no sigue a Luna")
        self.assertEqual(datos_visor(rex), [])

    def test_el_texto_no_puede_inyectar_codigo(self):
        ana = self.entrar("ana@gmail.com")
        self.subir(ana, "</script><script>alert(1)</script>")
        pagina = self.entrar("beto@gmail.com").get("/").text
        self.assertNotIn("<script>alert(1)", pagina)
        self.assertEqual(datos_visor(pagina)[0]["historias"][0]["texto"], "</script><script>alert(1)</script>")

    def test_solo_fotos_validas_y_con_limite_por_dia(self):
        ana = self.entrar("ana@gmail.com")
        self.subir(ana, contenido=b"<?php system($_GET['x']); ?>")
        sin_foto = ana.post("/historias", data={"texto": "hola"}, follow_redirects=False)
        self.assertEqual(sin_foto.status_code, 303)
        with SessionLocal() as db:
            self.assertEqual(db.query(Historia).count(), 0)
            for _ in range(main.MAX_HISTORIAS_DIA):
                db.add(Historia(perfil_id=1, imagen="/uploads/historias/x.webp",
                                expira=datetime.now() + timedelta(hours=10)))
            db.commit()
        self.subir(ana)
        with SessionLocal() as db:
            self.assertEqual(db.query(Historia).count(), main.MAX_HISTORIAS_DIA)

    # ------------------------------------------------------------ vistas y corazón
    def test_vistas_y_corazon(self):
        hid, _ = self.historia_directa()
        toby = self.entrar("beto@gmail.com")
        self.assertEqual(toby.post(f"/api/historia/{hid}/vista").status_code, 200)
        toby.post(f"/api/historia/{hid}/vista")
        ana = self.entrar("ana@gmail.com")
        ana.post(f"/api/historia/{hid}/vista")  # la propia no cuenta
        with SessionLocal() as db:
            self.assertEqual([(v.perfil_id, v.me_gusta) for v in db.query(VistaHistoria)], [(2, False)])

        self.assertEqual(toby.post(f"/api/historia/{hid}/corazon").json(), {"me_gusta": True})
        self.assertEqual(toby.post(f"/api/historia/{hid}/corazon").json(), {"me_gusta": False})
        toby.post(f"/api/historia/{hid}/corazon")
        avisos = self.avisos(1)
        self.assertEqual(avisos, ["A Toby le encantó tu historia."])
        self.assertEqual(ana.post(f"/api/historia/{hid}/corazon").status_code, 400, "no a la propia")

        propia = datos_visor(ana.get("/").text)[0]
        self.assertTrue(propia["mia"])
        self.assertEqual(propia["historias"][0]["vistas"], 1)
        self.assertEqual(propia["historias"][0]["vieron"], [{"nombre": "Toby", "corazon": True}])
        self.assertTrue(datos_visor(toby.get("/").text)[0]["historias"][0]["vista"], "Toby ya la vio")

    def test_otra_persona_no_puede_borrarla(self):
        hid, imagen = self.historia_directa()
        r = self.entrar("beto@gmail.com").post(f"/historia/{hid}/eliminar")
        self.assertEqual(r.status_code, 404)
        self.assertTrue(self.existe(imagen))
        r = self.entrar("ana@gmail.com").post(f"/historia/{hid}/eliminar", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertFalse(self.existe(imagen))
        with SessionLocal() as db:
            self.assertEqual(db.query(Historia).count(), 0)

    # ------------------------------------------------------------ vencimiento
    def test_al_vencer_desaparece_con_su_foto(self):
        vieja, imagen_vieja = self.historia_directa(horas_restantes=-1)
        nueva, imagen_nueva = self.historia_directa(horas_restantes=5)
        toby = self.entrar("beto@gmail.com")
        self.assertEqual(toby.post(f"/api/historia/{vieja}/vista").status_code, 404)
        self.assertEqual(toby.post(f"/api/historia/{vieja}/corazon").status_code, 404)
        grupos = datos_visor(toby.get("/").text)  # el inicio también limpia las vencidas
        self.assertEqual([h["id"] for h in grupos[0]["historias"]], [nueva])
        self.assertFalse(self.existe(imagen_vieja))
        self.assertTrue(self.existe(imagen_nueva))
        with SessionLocal() as db:
            self.assertEqual([h.id for h in db.query(Historia)], [nueva])

    def test_borrar_el_perfil_borra_sus_historias(self):
        _, imagen = self.historia_directa()
        with SessionLocal() as db:
            u = db.get(Usuario, 1)
            main.borrar_perfil(db, u, db.get(Perfil, 1))
            self.assertEqual(db.query(Historia).count(), 0)
        self.assertFalse(self.existe(imagen))

    # ------------------------------------------------------------ Pawibook Negocios
    def test_el_negocio_publica_historias_y_ve_sus_numeros(self):
        carla = self.entrar("carla@gmail.com")
        r = self.subir(carla, "Vacunación gratis el sábado", ruta="/business/historias")
        self.assertEqual(r.status_code, 303)
        self.assertIn("/publicaciones#historias", r.headers["location"])
        with SessionLocal() as db:
            h = db.query(Historia).one()
            self.assertEqual(h.perfil_id, 3)
            db.add(Seguimiento(usuario_id=2, perfil_id=3))
            db.commit()
        toby = self.entrar("beto@gmail.com")
        self.assertIn('data-ver-historias="3"', toby.get("/").text)
        toby.post(f"/api/historia/{h.id}/vista")
        toby.post(f"/api/historia/{h.id}/corazon")
        with SessionLocal() as db:
            aviso = db.query(Notificacion).filter(Notificacion.perfil_id == 3).one()
            self.assertEqual(aviso.enlace, "/business/publicaciones#historias")
        pagina = carla.get("/business/publicaciones").text
        self.assertIn("Vacunación gratis el sábado", pagina)
        self.assertIn("1 vista · 1 ❤️", pagina)
        self.assertEqual(self.entrar("ana@gmail.com").post(f"/business/historia/{h.id}/eliminar").status_code, 404)


if __name__ == "__main__":
    unittest.main()
