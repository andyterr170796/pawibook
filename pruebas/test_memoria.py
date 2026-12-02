"""Pruebas de mascotas "en memoria" (espacio Personal), del match que apaga "busca pareja" y del buscador.

- En memoria: solo el dueño ve el perfil (los demás reciben 404); no sale en inicios, búsquedas, mapa, pareja
  ni Pawi; no se puede seguir; deja de ser la mascota activa; se puede deshacer.
- Pareja: con match las dos dejan de "buscar pareja" y el match sigue visible en /pareja.
- Buscar: tus propios perfiles (p. ej. tu veterinaria) también salen, marcados como tuyos.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import asistente  # noqa: E402
import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Perfil, Publicacion, SessionLocal, Seguimiento, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"
HASH = utilidades.hash_password(CLAVE)
ADULTO = date.today() - timedelta(days=3 * 365)


class Escenario(unittest.TestCase):
    """Ana: Luna (1, perra) y Kira (2, gata) + Veterinaria Delta (5). Beto: Toby (3, perro) y Max (4, perro)."""

    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", password_hash=HASH, perfil_activo_id=1),
                Usuario(id=2, nombre="Beto Ruiz", email="beto@gmail.com", password_hash=HASH, perfil_activo_id=3),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="perro", sexo="hembra",
                       fecha_nacimiento=ADULTO, busca_pareja=True, distrito="Surco", lat=-12.14, lng=-76.99),
                Perfil(id=2, usuario_id=1, tipo="mascota", handle="kira", nombre="Kira", especie="gato",
                       fecha_nacimiento=ADULTO, distrito="Surco", lat=-12.14, lng=-76.99),
                Perfil(id=3, usuario_id=2, tipo="mascota", handle="toby", nombre="Toby", especie="perro", sexo="macho",
                       fecha_nacimiento=ADULTO, busca_pareja=True, distrito="Surco"),
                Perfil(id=4, usuario_id=2, tipo="mascota", handle="max", nombre="Max", especie="perro", sexo="macho",
                       fecha_nacimiento=ADULTO, busca_pareja=True),
                Perfil(id=5, usuario_id=1, tipo="entidad", handle="veterinaria-delta", nombre="Veterinaria Delta",
                       categoria="veterinaria", distrito="Surco", lat=-12.15, lng=-76.99),
            ])
            db.add_all([Publicacion(id=1, perfil_id=2, texto="Kira tomando sol"),
                        Seguimiento(usuario_id=2, perfil_id=2)])  # Beto sigue a Kira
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

    def entrar(self, email="ana@gmail.com"):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def kira(self):
        with SessionLocal() as db:
            return db.get(Perfil, 2)


class PruebasEnMemoria(Escenario):
    def poner_en_memoria(self, ana, **datos):
        datos = {"fecha_partida": (date.today() - timedelta(days=2)).isoformat(),
                 "mensaje": "Gracias por todo, Kira.", **datos}
        return ana.post("/perfil/2/memoria", data=datos, follow_redirects=False)

    def test_solo_el_dueno_la_ve(self):
        ana = self.entrar()
        perfil = ana.get("/p/kira").text
        menu = perfil[perfil.index('<details class="menu-mas">'):]
        self.assertIn('href="/perfil/2/memoria"', menu[:menu.index("</details>")], "la opción está en «Más» de su perfil")
        r = self.poner_en_memoria(ana)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/personal"))
        kira = self.kira()
        self.assertTrue(kira.en_memoria)
        self.assertEqual(kira.mensaje_memoria, "Gracias por todo, Kira.")
        personal = ana.get("/personal").text
        self.assertIn("Kira", personal)
        self.assertIn("Gracias por todo, Kira.", personal)
        self.assertIn("Solo tú ves este perfil", ana.get("/p/kira").text)

        beto = self.entrar("beto@gmail.com")
        self.assertEqual(beto.get("/p/kira").status_code, 404)
        self.assertNotIn("Kira tomando sol", beto.get("/").text, "sus publicaciones salen del inicio de otros")
        self.assertNotIn('href="/p/kira"', beto.get("/buscar?q=kira").text)
        self.assertNotIn('href="/p/kira"', beto.get("/amigos").text)
        self.assertEqual(beto.post("/api/seguir/2").status_code, 400)
        self.assertNotIn("Kira", TestClient(main.app).get("/p/kira").text)
        r = asistente._buscar({"tipo": "mascota", "categoria": None, "texto": "Kira", "distrito": None})
        self.assertEqual(r["total"], 0, "Pawi tampoco la muestra")
        self.assertEqual(main.nombre_familia(db_usuario(1)), "La familia de Luna")

    def test_deja_de_ser_la_mascota_activa_y_no_se_agenda(self):
        ana = self.entrar()
        ana.post("/perfil/activar/2")
        self.poner_en_memoria(ana)
        with SessionLocal() as db:
            self.assertEqual(db.get(Usuario, 1).perfil_activo_id, 1, "pasa a Luna")
        self.assertNotIn('action="/perfil/activar/2"', ana.get("/mis-perfiles").text)
        r = asistente._agendar({"mascota_id": 2, "tipo": "vacuna", "titulo": "Vacuna", "fecha": date.today().isoformat(),
                                "hora": None, "lugar": None, "notas": None, "alerta_dias": None}, 1)
        self.assertFalse(r["ok"])

    def test_si_era_la_unica_mascota_personal_sigue_disponible(self):
        with SessionLocal() as db:
            db.query(Perfil).filter(Perfil.id == 1).delete()
            db.query(Usuario).filter(Usuario.id == 1).update({"perfil_activo_id": 2})
            db.commit()
        ana = self.entrar()
        self.poner_en_memoria(ana)
        self.assertEqual(ana.get("/personal").status_code, 200)
        self.assertEqual(ana.get("/", follow_redirects=False).headers["location"], "/perfil/nuevo")

    def test_fecha_invalida_y_deshacer(self):
        ana = self.entrar()
        r = self.poner_en_memoria(ana, fecha_partida=(date.today() + timedelta(days=3)).isoformat())
        self.assertEqual(r.status_code, 200)
        self.assertIn("no puede ser futura", r.text)
        self.assertFalse(self.kira().en_memoria)
        self.poner_en_memoria(ana)
        quitar = 'action="/perfil/2/memoria/quitar"'
        self.assertIn(quitar, ana.get("/personal").text, "«Quitar de memoria» está a la vista en Personal")
        self.assertIn(quitar, ana.get("/p/kira").text, "y en su perfil")
        ana.post("/perfil/2/memoria/quitar")
        self.assertFalse(self.kira().en_memoria)
        self.assertEqual(self.entrar("beto@gmail.com").get("/p/kira").status_code, 200)

    def test_en_el_menu_y_en_mis_mascotas_lleva_a_personal(self):
        ana = self.entrar()
        self.poner_en_memoria(ana)
        inicio = ana.get("/perfil/nuevo").text  # cualquier página con el menú de arriba
        self.assertIn('href="/personal#recuerdo-2"', inicio, "Kira sale en «Usar Pawibook como» y lleva a Personal")
        self.assertNotIn('action="/perfil/activar/2"', inicio, "no se puede «usar» una mascota en memoria")
        tabla = ana.get("/mis-perfiles").text
        self.assertIn("Mis mascotas", tabla)
        self.assertIn("🌈 En memoria", tabla)
        self.assertIn('href="/personal#recuerdo-2"', tabla)
        self.assertNotIn('action="/perfil/activar/2"', tabla)
        self.assertIn('id="recuerdo-2"', ana.get("/personal").text, "el enlace baja hasta su recuerdo")

    def test_nadie_mas_puede_ponerla_en_memoria(self):
        beto = self.entrar("beto@gmail.com")
        self.assertEqual(beto.post("/perfil/2/memoria", data={"mensaje": "x"}).status_code, 404)
        self.assertEqual(beto.get("/perfil/2/memoria").status_code, 404)
        self.assertFalse(self.kira().en_memoria)


def db_usuario(uid):
    db = SessionLocal()
    u = db.get(Usuario, uid)
    _ = [x.nombre for x in u.perfiles]  # carga los perfiles antes de cerrar
    db.close()
    return u


class PruebasParejaYBuscar(Escenario):
    def test_con_match_ya_no_busca_pareja(self):
        ana, beto = self.entrar(), self.entrar("beto@gmail.com")
        self.assertEqual(ana.post("/api/pareja/interes/3").json()["estado"], "enviado")
        self.assertEqual(beto.post("/api/pareja/interes/1").json()["estado"], "match")
        with SessionLocal() as db:
            self.assertEqual((db.get(Perfil, 1).busca_pareja, db.get(Perfil, 3).busca_pareja), (False, False))
            self.assertTrue(db.get(Perfil, 4).busca_pareja, "Max sigue buscando")
        self.assertNotIn("Busca pareja", beto.get("/p/luna").text)
        pagina = ana.get("/pareja").text
        self.assertIn("Luna ya tiene match", pagina)
        self.assertIn("🎉 Match", pagina, "el match sigue a la vista")
        self.assertNotIn('data-interes="4"', pagina, "ya no recibe candidatos")

    def test_buscar_muestra_mi_negocio(self):
        ana = self.entrar()
        r = ana.get("/buscar?tipo=entidad&q=delta").text
        self.assertIn("Veterinaria Delta", r)
        self.assertIn("Tu negocio", r)
        self.assertNotIn('data-seguir="5"', r, "no se sigue a sí mismo")
        self.assertIn("Veterinaria Delta", self.entrar("beto@gmail.com").get("/buscar?tipo=entidad").text)

    def test_el_mapa_trae_el_distrito_de_los_negocios(self):
        datos = self.entrar("beto@gmail.com").get("/api/mapa").json()
        delta = next(m for m in datos["marcadores"] if m["nombre"] == "Veterinaria Delta")
        self.assertEqual(delta["distrito"], "Surco")
        self.assertEqual((delta["perfil"], delta["verificada"]), (True, False),
                         "se resalta por tener perfil, aunque no esté verificada")


if __name__ == "__main__":
    unittest.main()
