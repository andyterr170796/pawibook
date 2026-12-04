"""Pruebas de mascotas con varios dueños (familia.py): invitar por enlace o por correo, qué puede hacer cada dueño,
chat y notas privados, salir o quitar a alguien, y qué pasa si quien la creó elimina su cuenta.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    Base, DuenoMascota, Evento, MensajeFamilia, NotaMascota, Perfil, Publicacion, SessionLocal, Usuario, engine,
)

CLAVE = "ClaveSegura1"
HASH = utilidades.hash_password(CLAVE)


class PruebasFamiliaCompartida(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", password_hash=HASH, perfil_activo_id=1),
                Usuario(id=2, nombre="Beto Ruiz", email="beto@gmail.com", password_hash=HASH),
                Usuario(id=3, nombre="Carla Díaz", email="carla@gmail.com", password_hash=HASH),
                Usuario(id=4, nombre="Dani Paz", email="dani@gmail.com", password_hash=HASH),
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="gato"),
            ])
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

    def entrar(self, email):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def enlace(self, ana):
        ana.post("/p/luna/familia/enlace", follow_redirects=False)  # el enlace se muestra una sola vez
        pagina = ana.get("/p/luna/familia").text
        return re.search(r"/familia/unirse\?token=([\w-]+)", pagina).group(1)

    def sumar_a_beto(self):
        ana = self.entrar("ana@gmail.com")
        token = self.enlace(ana)
        beto = self.entrar("beto@gmail.com")
        self.assertIn("Aceptar", beto.get(f"/familia/unirse?token={token}").text)
        r = beto.post("/familia/unirse", data={"token": token}, follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/p/luna/familia"))
        return ana, beto, token

    def test_invitar_por_enlace_y_lo_que_puede_hacer_otro_dueno(self):
        ana, beto, token = self.sumar_a_beto()
        carla = self.entrar("carla@gmail.com")
        self.assertIn("ya no sirve", carla.get(f"/familia/unirse?token={token}").text, "el enlace es de un solo uso")
        with SessionLocal() as db:
            self.assertEqual(db.query(DuenoMascota).count(), 1)
            self.assertEqual(db.get(Usuario, 2).perfil_activo_id, 1, "no tenía mascota: Luna queda en uso")
        # Puede usarla, publicar, editar su perfil y llevar su calendario
        self.assertIn("compartida contigo", beto.get("/mis-perfiles").text)
        self.assertEqual(beto.post("/publicar", data={"texto": "Luna con Beto"}, follow_redirects=False).status_code, 303)
        self.assertEqual(beto.post("/perfil/1/editar", data={"nombre": "Luna", "especie": "gato", "raza": "Siamés"},
                                   follow_redirects=False).status_code, 303)
        beto.post("/calendario/evento", data={"mascota_id": "1", "tipo": "vacuna", "titulo": "Triple felina",
                                              "fecha": "2030-01-10"})
        with SessionLocal() as db:
            self.assertEqual(db.query(Publicacion).filter(Publicacion.perfil_id == 1).count(), 1)
            self.assertEqual(db.get(Perfil, 1).raza, "Siamés")
            self.assertEqual(db.query(Evento).filter(Evento.perfil_id == 1).count(), 1)
        self.assertNotIn('data-seguir="1"', beto.get("/p/luna").text, "no se sigue a su propia mascota")
        # No puede eliminarla, marcarla en memoria ni invitar o quitar a otros
        self.assertEqual(beto.post("/perfil/1/eliminar", data={"confirmar": "Luna"}).status_code, 404)
        self.assertEqual(beto.get("/perfil/1/memoria").status_code, 404)
        self.assertEqual(beto.post("/p/luna/familia/enlace").status_code, 403)
        self.assertEqual(beto.post("/p/luna/familia/quitar/1").status_code, 403)
        self.assertNotIn("Eliminar perfil", beto.get("/perfil/1/editar").text)
        self.assertNotIn("/perfil/1/memoria", beto.get("/p/luna").text)
        self.assertIn("Eliminar perfil", ana.get("/perfil/1/editar").text)

    def test_chat_y_notas_solo_para_sus_duenos(self):
        ana, beto, _ = self.sumar_a_beto()
        r = beto.post("/p/luna/familia/mensaje", data={"texto": "Hoy le toca su pastilla <b>"},
                      headers={"Accept": "application/json"})
        self.assertTrue(r.json()["ok"])
        self.assertIn('<span class="pill">1</span>', ana.get("/mis-perfiles").text, "Ana tiene 1 mensaje sin leer")
        familia = ana.get("/p/luna/familia").text
        self.assertIn("Hoy le toca su pastilla &lt;b&gt;", familia, "el texto se escapa")
        self.assertNotIn('<span class="pill">1</span>', ana.get("/mis-perfiles").text, "ya lo leyó")
        nuevos = ana.get("/api/familia/1/mensajes?despues=0").json()["mensajes"]
        self.assertEqual([x["texto"] for x in nuevos], ["Hoy le toca su pastilla <b>"])
        beto.post("/p/luna/familia/nota", data={"texto": "Alérgica al pollo"})
        with SessionLocal() as db:
            nota = db.query(NotaMascota).one()
        ana.post(f"/p/luna/familia/nota/{nota.id}/fijar")
        with SessionLocal() as db:
            self.assertTrue(db.get(NotaMascota, nota.id).fijada)
        carla = self.entrar("carla@gmail.com")
        self.assertEqual(carla.get("/p/luna/familia").status_code, 404)
        self.assertEqual(carla.get("/api/familia/1/mensajes").status_code, 404)
        self.assertEqual(carla.post("/p/luna/familia/mensaje", data={"texto": "hola"}).status_code, 404)
        self.assertEqual(carla.post(f"/p/luna/familia/nota/{nota.id}/eliminar").status_code, 404)
        with SessionLocal() as db:
            self.assertEqual(db.query(MensajeFamilia).count(), 1)

    def test_invitacion_por_correo_solo_para_esa_cuenta(self):
        ana = self.entrar("ana@gmail.com")
        ana.post("/p/luna/familia/correo", data={"email": "carla@gmail.com"})
        destino, asunto, _, texto = self.correos[-1]
        self.assertEqual(destino, "carla@gmail.com")
        self.assertIn("Luna", asunto)
        token = re.search(r"token=([\w-]+)", texto).group(1)
        dani = self.entrar("dani@gmail.com")
        self.assertIn("otro correo", dani.get(f"/familia/unirse?token={token}").text)
        dani.post("/familia/unirse", data={"token": token})
        carla = self.entrar("carla@gmail.com")
        carla.post("/familia/unirse", data={"token": token})
        with SessionLocal() as db:
            self.assertEqual([d.usuario_id for d in db.query(DuenoMascota)], [3])

    def test_salir_quitar_y_eliminar_la_cuenta_de_quien_la_creo(self):
        ana, beto, _ = self.sumar_a_beto()
        token = self.enlace(ana)
        carla = self.entrar("carla@gmail.com")
        carla.post("/familia/unirse", data={"token": token})
        carla.post("/p/luna/familia/salir")
        with SessionLocal() as db:
            self.assertEqual([d.usuario_id for d in db.query(DuenoMascota)], [2])
        self.assertEqual(carla.get("/p/luna/familia").status_code, 404)
        # Ana elimina su cuenta: Luna no se borra, pasa a Beto (que la administra desde entonces)
        r = ana.post("/cuenta/eliminar", data={"confirmar": "ELIMINAR", "password": CLAVE}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            luna = db.get(Perfil, 1)
            self.assertIsNotNone(luna)
            self.assertEqual(luna.usuario_id, 2)
            self.assertEqual(db.query(DuenoMascota).count(), 0)
            self.assertIsNone(db.get(Usuario, 1))
        self.assertEqual(beto.post("/p/luna/familia/enlace", follow_redirects=False).status_code, 303,
                         "ahora Beto administra")

    def test_pawi_conoce_la_familia_y_agenda_en_las_compartidas(self):
        import asistente
        ana, beto, _ = self.sumar_a_beto()
        beto.post("/p/luna/familia/mensaje", data={"texto": "hola"})
        guia = asistente.prompt_sistema(1, 1)
        for tema in ("/p/{handle}/familia", "Apariencia", "Sugerido para ti", "/personal", "emprendimientos",
                     "todo el Perú", "Citas en línea"):
            self.assertIn(tema, guia, tema)
        self.assertIn("1 mensajes sin leer", guia, "Ana tiene un mensaje de Beto sin leer")
        self.assertIn("la administra el usuario", guia)
        del_otro = asistente.prompt_sistema(2, 1)
        self.assertIn("compartida: la administra otra cuenta", del_otro)
        self.assertNotIn("hola", del_otro.split("--- DATOS DEL USUARIO ---")[1], "Pawi no ve el chat")
        r = asistente._agendar({"mascota_id": 1, "tipo": "vacuna", "titulo": "Triple felina", "fecha": "2030-02-01",
                                "hora": None, "lugar": None, "notas": None, "alerta_dias": 1}, 2)
        self.assertTrue(r["ok"], r)
        r = asistente._agendar({"mascota_id": 1, "tipo": "vacuna", "titulo": "X", "fecha": "2030-02-01",
                                "hora": None, "lugar": None, "notas": None, "alerta_dias": None}, 3)
        self.assertFalse(r["ok"], "Carla no es dueña de Luna")


if __name__ == "__main__":
    unittest.main()
