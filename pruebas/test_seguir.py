"""Pruebas de "seguir" por cuenta (el dueño sigue a mascotas y negocios) y de los anuncios gratis.

- Seguir es de la cuenta: el inicio, los amigos y las historias no cambian al cambiar de mascota activa.
- No se siguen las propias mascotas; el aviso dice "La familia de …" (no el nombre del dueño).
- Las familias que siguen a una mascota reciben el aviso si se pierde (en su mascota).
- La migración pasa los seguimientos viejos (mascota→perfil) a las cuentas una sola vez, sin repetir.
- Anuncios: gratis para cualquier negocio, sin planes ni precios; la duración elegida manda al aprobarse.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402

import main  # noqa: E402
import migrar_bd  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    Anuncio, Base, Historia, Notificacion, Perfil, Publicacion, ReportePerdido, SessionLocal, Seguimiento,
    Usuario, VistaHistoria, engine,
)

CLAVE = "ClaveSegura1"
HASH = utilidades.hash_password(CLAVE)


class Escenario(unittest.TestCase):
    """Ana tiene a Luna (1) y Kira (2); Beto a Toby (3) y Max (4); Carla la Vet Carla (5)."""

    def setUp(self):
        Base.metadata.drop_all(engine)
        with engine.begin() as con:  # por si una prueba anterior dejó la tabla vieja
            con.execute(text("DROP TABLE IF EXISTS seguimientos_antiguos"))
            con.execute(text("DROP TABLE IF EXISTS seguimientos"))
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", password_hash=HASH, perfil_activo_id=1),
                Usuario(id=2, nombre="Beto Ruiz", email="beto@gmail.com", password_hash=HASH, perfil_activo_id=3),
                Usuario(id=3, nombre="Carla Díaz", email="carla@gmail.com", password_hash=HASH),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="perro"),
                Perfil(id=2, usuario_id=1, tipo="mascota", handle="kira", nombre="Kira", especie="gato"),
                Perfil(id=3, usuario_id=2, tipo="mascota", handle="toby", nombre="Toby", especie="perro"),
                Perfil(id=4, usuario_id=2, tipo="mascota", handle="max", nombre="Max", especie="perro"),
                Perfil(id=5, usuario_id=3, tipo="entidad", handle="vet-carla", nombre="Vet Carla",
                       categoria="veterinaria"),
            ])
            db.add_all([Publicacion(id=1, perfil_id=3, texto="Toby en la playa"),
                        Publicacion(id=2, perfil_id=5, texto="Campaña de vacunación")])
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

    def entrar(self, email="ana@gmail.com"):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def seguimientos(self):
        with SessionLocal() as db:
            return sorted((s.usuario_id, s.perfil_id) for s in db.query(Seguimiento))


class PruebasSeguirPorCuenta(Escenario):
    def test_el_inicio_y_los_amigos_son_de_la_cuenta(self):
        ana = self.entrar()
        r = ana.post("/api/seguir/3")  # con Luna activa
        self.assertEqual(r.json(), {"siguiendo": True, "seguidores": 1})
        self.assertEqual(self.seguimientos(), [(1, 3)], "lo sigue la cuenta, no Luna")
        self.assertIn("Toby en la playa", ana.get("/").text)
        ana.post("/perfil/activar/2")  # cambia a Kira
        self.assertIn("Toby en la playa", ana.get("/").text, "el inicio no cambia al cambiar de mascota")
        self.assertIn('data-seguir="3"', ana.get("/amigos").text)
        self.assertEqual(ana.post("/api/seguir/3").json()["siguiendo"], False, "Kira también lo deja de seguir")
        self.assertEqual(self.seguimientos(), [])

    def test_no_se_siguen_las_propias_mascotas(self):
        ana = self.entrar()
        self.assertEqual(ana.post("/api/seguir/2").status_code, 400)
        self.assertEqual(self.seguimientos(), [])

    def test_el_aviso_nombra_a_la_familia_y_no_al_dueno(self):
        self.entrar().post("/api/seguir/3")
        with SessionLocal() as db:
            aviso = db.query(Notificacion).filter(Notificacion.perfil_id == 3).one().texto
        self.assertEqual(aviso, "La familia de Luna y Kira empezó a seguir a Toby.")
        self.assertNotIn("Ana", aviso)
        pagina = self.entrar("beto@gmail.com").get("/amigos?tab=seguidores").text
        self.assertIn("La familia de Luna y Kira", pagina)
        self.assertIn("Sigue a Toby", pagina)
        self.assertIn('data-seguir="1"', pagina, "Beto puede seguir de vuelta a Luna")

    def test_seguir_un_negocio_cuenta_en_su_panel(self):
        self.entrar().post("/api/seguir/5")
        self.assertIn("Campaña de vacunación", self.entrar().get("/").text)
        panel = self.entrar("carla@gmail.com").get("/business/").text
        self.assertRegex(panel, r"<b>1</b><span>Seguidores</span>")

    def test_si_se_pierde_avisan_a_las_familias_que_la_siguen(self):
        self.entrar().post("/api/seguir/3")
        with SessionLocal() as db:
            r = ReportePerdido(usuario_id=2, mascota_id=3, tipo="perdido", nombre="Toby", especie="perro",
                               distrito="Lince", fecha=date.today(), telefono="+51 999 000 000")
            db.add(r)
            db.commit()
            main.avisar_reporte(db, r)
            db.commit()
            avisos = [(n.perfil_id, n.texto) for n in db.query(Notificacion).filter(Notificacion.tipo == "perdido")]
        self.assertEqual(len(avisos), 1)
        self.assertEqual(avisos[0][0], 1, "llega a la mascota activa de Ana")
        self.assertIn("Tu amigo Toby se perdió", avisos[0][1])

    def test_las_historias_vistas_son_de_la_cuenta(self):
        with SessionLocal() as db:
            h = Historia(perfil_id=3, imagen="/uploads/historias/x.webp", expira=datetime.now() + timedelta(hours=5))
            db.add(h)
            db.add(Seguimiento(usuario_id=1, perfil_id=3))
            db.commit()
            hid = h.id
        ana = self.entrar()
        ana.post(f"/api/historia/{hid}/vista")  # con Luna
        ana.post("/perfil/activar/2")
        ana.post(f"/api/historia/{hid}/vista")  # con Kira: no cuenta dos veces
        with SessionLocal() as db:
            self.assertEqual(db.query(VistaHistoria).count(), 1)


class PruebasMigracion(Escenario):
    def test_los_seguimientos_viejos_pasan_a_las_cuentas_una_vez(self):
        with engine.begin() as con:
            con.execute(text("CREATE TABLE seguimientos (id INTEGER PRIMARY KEY, seguidor_id INTEGER NOT NULL, "
                             "seguido_id INTEGER NOT NULL, creado TIMESTAMP)"))
            # Luna y Kira (Ana) siguen a Toby: una sola fila para la cuenta. Luna sigue a Kira (su hermana): se omite.
            con.execute(text("INSERT INTO seguimientos (id, seguidor_id, seguido_id, creado) VALUES "
                             "(1, 1, 3, '2026-11-01 10:00:00'), (2, 2, 3, '2026-11-02 10:00:00'), "
                             "(3, 1, 2, '2026-11-03 10:00:00'), (4, 3, 1, '2026-11-04 10:00:00'), "
                             "(5, 4, 5, '2026-11-05 10:00:00')"))
        self.assertEqual(migrar_bd.migrar_seguimientos(), 3)
        self.assertEqual(self.seguimientos(), [(1, 3), (2, 1), (2, 5)])
        tablas = set(inspect(engine).get_table_names())
        self.assertIn("seguimientos_antiguos", tablas, "la tabla vieja queda como respaldo")
        self.assertNotIn("seguimientos", tablas)
        self.assertEqual(migrar_bd.migrar_seguimientos(), 0, "no se vuelve a copiar")
        with SessionLocal() as db:
            db.query(Seguimiento).delete()
            db.commit()
        migrar_bd.migrar(silencioso=True)
        self.assertEqual(self.seguimientos(), [], "dejar de seguir a todos no revive los viejos")

    def test_los_anuncios_pagados_y_gratuitos_cambian_de_nombre(self):
        with SessionLocal() as db:
            db.add_all([Anuncio(perfil_id=5, tipo="pagado", categoria="promocion", titulo="A"),
                        Anuncio(perfil_id=5, tipo="gratuito", categoria="adopcion", titulo="B")])
            db.commit()
        self.assertEqual(migrar_bd.renombrar_valores(), 2)
        with SessionLocal() as db:
            self.assertEqual(sorted(a.tipo for a in db.query(Anuncio)), ["comercial", "solidario"])


class PruebasAnunciosGratis(Escenario):
    def test_cualquier_negocio_anuncia_gratis_y_sin_precios(self):
        carla = self.entrar("carla@gmail.com")
        for pagina in ("/business/anuncios", "/business/"):
            html = carla.get(pagina).text
            self.assertNotIn("S/", html, pagina)
            self.assertNotIn("Pagado", html, pagina)
        self.assertNotIn("S/", TestClient(main.app, base_url="http://business.localhost:8001").get("/").text,
                         "la portada de Negocios tampoco muestra precios")
        r = carla.post("/business/anuncios/nuevo", data={"categoria": "adopcion", "titulo": "Adopta",
                                                         "duracion": "semana"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            a = db.query(Anuncio).one()
            self.assertEqual((a.tipo, a.categoria, a.plan, a.estado), ("solidario", "adopcion", "semana", "pendiente"))
            db.query(Usuario).filter(Usuario.id == 1).update({"es_admin": True})
            db.commit()
        self.entrar().post(f"/admin/anuncio/{a.id}/aprobar")
        with SessionLocal() as db:
            a = db.get(Anuncio, a.id)
            self.assertEqual((a.estado, a.fecha_fin), ("activo", date.today() + timedelta(days=7)))
        inicio = self.entrar("beto@gmail.com").get("/").text
        self.assertIn("Campañas solidarias", inicio)
        self.assertIn("Adopta", inicio, "el anuncio aprobado aparece en el inicio de las familias")

    def test_valores_raros_del_formulario_no_rompen(self):
        carla = self.entrar("carla@gmail.com")
        carla.post("/business/anuncios/nuevo", data={"categoria": "<script>", "titulo": "Oferta",
                                                     "duracion": "siempre", "tipo": "pagado"})
        with SessionLocal() as db:
            a = db.query(Anuncio).one()
            self.assertEqual((a.tipo, a.categoria, a.plan), ("comercial", "promocion", "mes"))


if __name__ == "__main__":
    unittest.main()
