"""Pruebas de las citas en línea: el negocio publica sus turnos, la familia pide una hora libre y el negocio la
confirma (entra al calendario de la mascota), dice que no puede o la cancela.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import citas  # noqa: E402
import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    AgendaCitas, Base, Cita, Evento, Notificacion, Perfil, SessionLocal, Usuario, engine,
)

CLAVE = "ClaveSegura1"
HASH = utilidades.hash_password(CLAVE)
# El próximo lunes (al menos mañana): sus turnos nunca están «a menos de una hora»
HOY = date.today()
LUNES = HOY + timedelta(days=(7 - HOY.weekday()) % 7 or 7)


class PruebasCitas(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", password_hash=HASH),
                Usuario(id=2, nombre="Carla Díaz", email="carla@gmail.com", password_hash=HASH, perfil_activo_id=4),
                Usuario(id=3, nombre="Beto Ruiz", email="beto@gmail.com", password_hash=HASH, perfil_activo_id=5),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="entidad", handle="vete-ana", nombre="Vete Ana",
                       categoria="veterinaria", direccion="Av. Sol 123"),
                Perfil(id=2, usuario_id=3, tipo="entidad", handle="tienda-beto", nombre="Tienda Beto", categoria="tienda"),
                Perfil(id=4, usuario_id=2, tipo="mascota", handle="luna", nombre="Luna", especie="gato"),
                Perfil(id=5, usuario_id=3, tipo="mascota", handle="toby", nombre="Toby", especie="perro"),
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

    def configurar(self, c, **extra):
        datos = {"activa": "1", "d0_am": "1", "d0_am_desde": "09:00", "d0_am_hasta": "11:00", "duracion": "30",
                 "cupos": "1", "dias_adelante": "30", "servicios": "Consulta general\nVacunación\nVacunación",
                 "indicaciones": "Trae su carnet de vacunas"}
        datos.update(extra)
        return c.post("/business/citas/configurar", data=datos, follow_redirects=False)

    def pedir(self, c, hora="09:00", dia=LUNES, **extra):
        datos = {"servicio": "Consulta general", "turno": f"{dia.isoformat()}T{hora}", "mascota": "4",
                 "telefono": "999 888 777", "mensaje": "Estornuda mucho"}
        datos.update(extra)
        return c.post("/p/vete-ana/cita", data=datos, follow_redirects=False)

    # ------------------------------------------------------------ flujo completo
    def test_configurar_pedir_confirmar_y_cancelar(self):
        ana = self.entrar("ana@gmail.com")
        self.assertEqual(self.configurar(ana).status_code, 303)
        with SessionLocal() as db:
            agenda = db.query(AgendaCitas).one()
            self.assertEqual(citas.servicios_de(agenda), ["Consulta general", "Vacunación"], "sin repetidos")
            self.assertEqual(citas.horario_de(agenda), {"0": {"am": ["09:00", "11:00"]}})
        self.assertNotIn("Reservar cita", ana.get("/p/vete-ana").text, "el negocio no se reserva a sí mismo")

        carla = self.entrar("carla@gmail.com")
        perfil = carla.get("/p/vete-ana").text
        self.assertIn('href="/p/vete-ana/cita"', perfil)
        form = carla.get("/p/vete-ana/cita").text
        for hora in ("09:00", "09:30", "10:00", "10:30"):
            self.assertIn(f'value="{LUNES.isoformat()}T{hora}"', form)
        self.assertNotIn(f'value="{LUNES.isoformat()}T11:00"', form, "11:00 + 30 min se pasa del turno")
        self.assertIn("Trae su carnet de vacunas", form)

        r = self.pedir(carla)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/citas#cita-1"))
        with SessionLocal() as db:
            c = db.get(Cita, 1)
            self.assertEqual((c.estado, c.hora, c.mascota_id, c.servicio), ("pendiente", "09:00", 4, "Consulta general"))
            aviso = db.query(Notificacion).filter(Notificacion.perfil_id == 1).one()
            self.assertTrue(aviso.enlace.startswith("/business/citas"), aviso.enlace)
        self.assertEqual(self.correos[-1][0], "ana@gmail.com")
        self.assertNotIn(f'value="{LUNES.isoformat()}T09:00"', carla.get("/p/vete-ana/cita").text,
                         "un turno con su único cupo ocupado ya no se ofrece")

        # El negocio la ve con los datos de contacto y la confirma
        agenda_html = ana.get(f"/business/citas?dia={LUNES.isoformat()}").text
        self.assertIn("Carla Díaz", agenda_html)
        self.assertIn("999 888 777", agenda_html)
        self.assertIn("Estornuda mucho", agenda_html)
        r = ana.post("/business/citas/1/responder", data={"accion": "confirmar", "nota": "Llega 10 min antes"},
                     follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            c = db.get(Cita, 1)
            self.assertEqual(c.estado, "confirmada")
            ev = db.get(Evento, c.evento_id)
            self.assertEqual((ev.perfil_id, ev.tipo, ev.fecha, ev.hora, ev.alerta_dias), (4, "veterinaria", LUNES, "09:00", 1))
            self.assertIn("Vete Ana", ev.titulo)
            self.assertTrue(db.query(Notificacion).filter(Notificacion.perfil_id == 4,
                                                          Notificacion.clave == "cita-confirmada:1").first())
        self.assertEqual(self.correos[-1][0], "carla@gmail.com")
        mis = carla.get("/citas").text
        self.assertIn("Confirmada", mis)
        self.assertIn("Llega 10 min antes", mis)

        # La familia cancela: sale de su calendario y el turno vuelve a estar libre
        self.assertEqual(carla.post("/citas/1/cancelar", follow_redirects=False).status_code, 303)
        with SessionLocal() as db:
            c = db.get(Cita, 1)
            self.assertEqual((c.estado, c.cancelada_por, c.evento_id), ("cancelada", "familia", None))
            self.assertEqual(db.query(Evento).count(), 0)
        self.assertIn(f'value="{LUNES.isoformat()}T09:00"', carla.get("/p/vete-ana/cita").text)

    def test_negocio_dice_que_no_puede_y_cancela(self):
        ana = self.entrar("ana@gmail.com")
        self.configurar(ana)
        carla = self.entrar("carla@gmail.com")
        self.pedir(carla, "09:00")
        self.pedir(carla, "10:00")
        ana.post("/business/citas/1/responder", data={"accion": "rechazar", "nota": "Ese día no hay doctor"})
        ana.post("/business/citas/2/responder", data={"accion": "confirmar"})
        ana.post("/business/citas/2/cancelar", data={"nota": "Emergencia en la clínica"})
        with SessionLocal() as db:
            self.assertEqual(db.get(Cita, 1).estado, "rechazada")
            dos = db.get(Cita, 2)
            self.assertEqual((dos.estado, dos.cancelada_por), ("cancelada", "negocio"))
            self.assertEqual(db.query(Evento).count(), 0, "la cita cancelada sale del calendario")
            textos = [n.texto for n in db.query(Notificacion).filter(Notificacion.perfil_id == 4)]
        self.assertTrue(any("Ese día no hay doctor" in t for t in textos))
        self.assertTrue(any("Emergencia en la clínica" in t for t in textos))
        mis = carla.get("/citas").text
        self.assertIn("Elegir otro horario", mis)

    # ------------------------------------------------------------ validaciones y límites
    def test_validaciones_al_pedir(self):
        ana = self.entrar("ana@gmail.com")
        self.configurar(ana)
        carla = self.entrar("carla@gmail.com")
        self.assertEqual(self.pedir(carla, servicio="Cirugía láser").status_code, 400, "servicio que no ofrece")
        self.assertEqual(self.pedir(carla, telefono="12").status_code, 400)
        self.assertEqual(self.pedir(carla, "08:00").status_code, 409, "fuera de su horario")
        self.assertEqual(self.pedir(carla, "09:15").status_code, 409, "no es el inicio de un turno")
        self.assertEqual(self.pedir(carla, dia=LUNES - timedelta(days=7)).status_code, 409, "un día que ya pasó")
        self.assertEqual(self.pedir(carla, dia=LUNES + timedelta(days=1)).status_code, 409, "el martes no atiende")
        self.assertEqual(self.pedir(carla, turno="mañana").status_code, 400)
        self.assertEqual(self.pedir(carla, mascota="5").status_code, 303, "una mascota ajena no se guarda")
        with SessionLocal() as db:
            self.assertIsNone(db.query(Cita).one().mascota_id)
        self.assertEqual(self.pedir(carla, "09:30").status_code, 303)
        self.assertEqual(self.pedir(carla, "10:00").status_code, 303)
        r = self.pedir(carla, "10:30")
        self.assertEqual(r.status_code, 400, "máximo de citas por venir en un mismo negocio")
        self.assertIn("Cancela alguna", r.text)
        self.assertEqual(ana.post("/p/vete-ana/cita", data={"turno": "x"}).status_code, 403, "su propio negocio")

    def test_cupos_y_citas_que_se_cruzan(self):
        ana = self.entrar("ana@gmail.com")
        self.configurar(ana, cupos="2")
        carla, beto = self.entrar("carla@gmail.com"), self.entrar("beto@gmail.com")
        self.assertEqual(self.pedir(carla).status_code, 303)
        self.assertEqual(self.pedir(beto, mascota="5").status_code, 303, "dos cupos a la misma hora")
        self.assertEqual(self.pedir(beto, mascota="5").status_code, 409, "ya no hay cupo")
        # Si el negocio alarga las citas a 60 min, la de las 9:00 también ocupa las 9:30
        self.configurar(ana, cupos="1", duracion="60")
        with SessionLocal() as db:
            agenda = db.query(AgendaCitas).one()
            tomadas = citas.citas_activas(db, 1, LUNES, LUNES)
            turnos = citas.turnos_del_dia(agenda, citas.horario_de(agenda), LUNES, tomadas, datetime.now())
        self.assertEqual(turnos, [("am", "09:00", False), ("am", "10:00", True)])

    def test_horario_que_no_sirve(self):
        ana = self.entrar("ana@gmail.com")
        self.configurar(ana, d0_am_desde="11:00", d0_am_hasta="09:00")
        self.configurar(ana, d0_pm="1", d0_pm_desde="10:00", d0_pm_hasta="18:00")  # la tarde empieza antes del fin
        self.configurar(ana, d0_am="", activa="1")  # activa sin ningún turno
        with SessionLocal() as db:
            self.assertEqual(db.query(AgendaCitas).count(), 0)
        self.configurar(ana, activa="")  # pausada: se guarda pero no se ofrece
        self.assertEqual(self.entrar("carla@gmail.com").get("/p/vete-ana/cita").status_code, 404)
        self.assertNotIn("Reservar cita", self.entrar("carla@gmail.com").get("/p/vete-ana").text)

    # ------------------------------------------------------------ permisos
    def test_cada_quien_maneja_lo_suyo(self):
        ana = self.entrar("ana@gmail.com")
        self.configurar(ana)
        carla = self.entrar("carla@gmail.com")
        self.pedir(carla)
        beto = self.entrar("beto@gmail.com")  # tiene otro negocio
        self.assertEqual(beto.post("/business/citas/1/responder", data={"accion": "confirmar"}).status_code, 404)
        self.assertEqual(beto.post("/business/citas/1/cancelar").status_code, 404)
        self.assertEqual(beto.post("/citas/1/cancelar").status_code, 404, "no es su cita")
        self.assertNotIn("999 888 777", beto.get("/business/citas").text)
        self.assertEqual(TestClient(main.app).get("/p/vete-ana/cita", follow_redirects=False).status_code, 303,
                         "sin sesión, a iniciar sesión")
        self.assertEqual(carla.get("/p/tienda-beto/cita").status_code, 404, "la tienda no recibe citas")
        with SessionLocal() as db:
            self.assertEqual(db.get(Cita, 1).estado, "pendiente")

    def test_buscar_mapa_y_mis_citas_muestran_las_citas(self):
        ana = self.entrar("ana@gmail.com")
        self.configurar(ana)
        with SessionLocal() as db:
            db.query(Perfil).filter(Perfil.id == 1).update({"lat": -12.1, "lng": -77.03})
            db.commit()
        carla = self.entrar("carla@gmail.com")
        self.assertIn("Citas en línea", carla.get("/buscar?tipo=entidad").text)
        marcador = next(x for x in carla.get("/api/mapa").json()["marcadores"] if x["nombre"] == "Vete Ana")
        self.assertTrue(marcador["citas"])
        vacio = carla.get("/citas").text
        self.assertIn("Reciben citas en línea", vacio, "sin citas aún: negocios que las reciben")
        self.assertIn("/p/vete-ana", vacio)


if __name__ == "__main__":
    unittest.main()
