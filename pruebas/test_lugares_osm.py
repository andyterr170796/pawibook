"""Pruebas de los locales de OpenStreetMap que salen en el mapa sin perfil (lugares_osm.py).

- Los archivos osm/lugares_peru.json y osm/restaurantes_pet_friendly.json son válidos: tipos conocidos, textos dentro del largo de cada columna (PostgreSQL
  no los corta), coordenadas en Lima y enlaces solo http(s).
- cargar() agrega, actualiza y quita según el archivo; no duplica a quien ya tiene perfil; respeta lo que el admin
  ocultó.
- Una base que ya existía recibe las columnas nuevas sin perder sus lugares (como pasa en Azure).
- El mapa y Pawi muestran los visibles con su fuente; el admin oculta en vez de borrar.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402

import asistente  # noqa: E402
import catalogos as cat  # noqa: E402
import lugares_osm  # noqa: E402
import main  # noqa: E402
import migrar_bd  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import ES_SQLITE, Base, Lugar, Perfil, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"


def local(osm_id, nombre, tipo="veterinaria", distrito="Miraflores", lat=-12.12, lng=-77.03, **extra):
    d = {"osm_id": osm_id, "nombre": nombre, "tipo": tipo, "direccion": "Av. Larco 100", "distrito": distrito,
         "telefono": "", "web": "", "horario": "", "lat": lat, "lng": lng}
    d.update(extra)
    return d


class PruebasArchivo(unittest.TestCase):
    def test_el_archivo_del_peru_es_valido(self):
        with open(lugares_osm.ARCHIVO, encoding="utf-8") as f:
            datos = json.load(f)
        self.assertIn("OpenStreetMap", datos["fuente"])
        lugares = datos["lugares"]
        self.assertGreater(len(lugares), 100)
        self.assertEqual(len({d["osm_id"] for d in lugares}), len(lugares), "osm_id repetido")
        for d in lugares:
            self.assertIn(d["tipo"], cat.TIPOS_LUGAR, d)
            self.assertTrue(d["nombre"].strip(), d)
            for campo, largo in lugares_osm.LARGOS.items():
                self.assertLessEqual(len(d[campo] or ""), largo, (campo, d))
            self.assertTrue(-18.4 < d["lat"] < 0 and -81.4 < d["lng"] < -68.6, d)  # dentro del Perú
            self.assertTrue(not d["web"] or d["web"].lower().startswith(("http://", "https://")), d)
        self.assertGreater(sum(1 for d in lugares if d["distrito"]), len(lugares) * 0.85, "casi todos con distrito")
        fuera_de_lima = [d for d in lugares if not (-12.6 < d["lat"] < -11.6 and -77.3 < d["lng"] < -76.6)]
        self.assertGreater(len(fuera_de_lima), 100, "también los de otros departamentos")
        self.assertTrue(any("Arequipa" in d["distrito"] for d in fuera_de_lima))

    def test_restaurantes_pet_friendly(self):
        if not os.path.exists(lugares_osm.ARCHIVO_RESTAURANTES):
            self.skipTest("sin archivo de restaurantes")
        with open(lugares_osm.ARCHIVO_RESTAURANTES, encoding="utf-8") as f:
            lugares = json.load(f)["lugares"]
        self.assertGreater(len(lugares), 5)
        self.assertEqual(len({d["osm_id"] for d in lugares}), len(lugares))
        for d in lugares:
            self.assertEqual(d["tipo"], "restaurante", d)
            self.assertTrue(-18.4 < d["lat"] < 0 and -81.4 < d["lng"] < -68.6, d)
            self.assertIn("http", d["descripcion"], "cada uno dice de dónde salió que acepta mascotas")
            for campo, largo in lugares_osm.LARGOS.items():
                self.assertLessEqual(len(d.get(campo) or ""), largo, (campo, d))

    def test_horario_y_web(self):
        self.assertEqual(lugares_osm._horario("Mo-Fr 09:00-18:00; Sa 09:00-13:00; Su off"),
                         "Lu-Vi 09:00-18:00 · Sá 09:00-13:00 · Do cerrado")
        self.assertEqual(lugares_osm._web("www.vet.pe"), "https://www.vet.pe")
        self.assertEqual(lugares_osm._web("javascript:alert(1)"), "")

    def test_punto_dentro_de_un_distrito(self):
        cuadrado = [((0, 0), (1, 0)), ((1, 0), (1, 1)), ((1, 1), (0, 1)), ((0, 1), (0, 0))]
        self.assertTrue(lugares_osm._dentro(0.5, 0.5, cuadrado))
        self.assertFalse(lugares_osm._dentro(1.5, 0.5, cuadrado))


class Escenario(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Admin", email="admin@gmail.com", es_admin=True,
                        password_hash=utilidades.hash_password(CLAVE), perfil_activo_id=1),
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="perro",
                       distrito="Miraflores", lat=-12.12, lng=-77.03),
                # Este negocio ya tiene perfil: su copia de OpenStreetMap no debe aparecer
                Perfil(id=2, usuario_id=1, tipo="entidad", handle="vet-sol", nombre="Veterinaria Sol",
                       categoria="veterinaria", lat=-12.1201, lng=-77.0301),
            ])
            db.commit()
        ajustar_secuencias()
        self.archivo = os.path.join(CARPETA, "lugares_prueba.json")
        self._parches = [patch.object(lugares_osm, "ARCHIVO", self.archivo),
                         patch.object(lugares_osm, "ARCHIVO_RESTAURANTES", self.archivo + ".no-existe"),
                         patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))]
        for p in self._parches:
            p.start()

    def tearDown(self):
        for p in self._parches:
            p.stop()
        engine.dispose()

    def escribir(self, lugares):
        with open(self.archivo, "w", encoding="utf-8") as f:
            json.dump({"fuente": lugares_osm.ATRIBUCION, "lugares": lugares}, f)

    def cargar(self):
        with SessionLocal() as db:
            return lugares_osm.cargar(db)

    def lugares(self):
        with SessionLocal() as db:
            return {l.osm_id: l for l in db.query(Lugar).filter(Lugar.osm_id.isnot(None))}

    def entrar(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": "admin@gmail.com", "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c


class PruebasCarga(Escenario):
    def test_agrega_actualiza_y_quita(self):
        self.escribir([local("node/1", "Vet Patitas", telefono="+51 1 4445555"),
                       local("node/2", "Pet Shop Firulais", tipo="tienda"),
                       local("node/3", "Veterinaria Sol")])  # tiene perfil (mismo nombre, a 15 m)
        self.assertEqual(self.cargar(), {"agregados": 2, "cambiados": 0, "quitados": 0})
        self.assertEqual(set(self.lugares()), {"node/1", "node/2"})
        self.assertEqual(self.cargar(), {"agregados": 0, "cambiados": 0, "quitados": 0}, "sin cambios no toca nada")

        self.escribir([local("node/1", "Vet Patitas", telefono="+51 1 999", horario="Lu-Sá 09:00-20:00")])
        self.assertEqual(self.cargar(), {"agregados": 0, "cambiados": 1, "quitados": 1})
        vet = self.lugares()["node/1"]
        self.assertEqual((vet.telefono, vet.horario), ("+51 1 999", "Lu-Sá 09:00-20:00"))
        with SessionLocal() as db:
            self.assertEqual(db.query(Lugar).count(), 1)

    def test_lo_oculto_sigue_oculto_y_lo_manual_no_se_toca(self):
        self.escribir([local("node/1", "Vet Patitas")])
        self.cargar()
        with SessionLocal() as db:
            db.query(Lugar).update({"oculto": True})
            db.add(Lugar(nombre="Parque Kennedy", tipo="parque", lat=-12.121, lng=-77.03))
            db.commit()
        self.cargar()
        self.assertTrue(self.lugares()["node/1"].oculto)
        with SessionLocal() as db:
            self.assertEqual(db.query(Lugar).filter(Lugar.osm_id.is_(None)).count(), 1)

    def test_textos_largos_se_recortan(self):
        self.escribir([local("node/1", "V" * 400, direccion="D" * 400, horario="H" * 400)])
        self.cargar()
        vet = self.lugares()["node/1"]
        self.assertEqual((len(vet.nombre), len(vet.direccion), len(vet.horario)), (150, 250, 250))

    @unittest.skipUnless(ES_SQLITE, "el ALTER TABLE de PostgreSQL lo cubre la migración al arrancar")
    def test_una_base_antigua_recibe_las_columnas_nuevas(self):
        with engine.begin() as con:
            con.execute(text("DROP TABLE lugares"))
            con.execute(text("CREATE TABLE lugares (id INTEGER PRIMARY KEY, nombre VARCHAR(150) NOT NULL, "
                             "tipo VARCHAR(30) NOT NULL, direccion VARCHAR(250), distrito VARCHAR(120), "
                             "descripcion TEXT, lat FLOAT NOT NULL, lng FLOAT NOT NULL, creado DATETIME)"))
            con.execute(text("INSERT INTO lugares (nombre, tipo, lat, lng) VALUES ('Parque Kennedy', 'parque', -12.1, -77.0)"))
        migrar_bd.migrar(silencioso=True)
        columnas = {c["name"] for c in inspect(engine).get_columns("lugares")}
        self.assertTrue({"osm_id", "telefono", "web", "horario", "oculto"} <= columnas)
        with SessionLocal() as db:
            parque = db.query(Lugar).one()
            self.assertEqual((parque.nombre, parque.oculto), ("Parque Kennedy", False))
        self.escribir([local("node/1", "Vet Patitas")])
        self.assertEqual(self.cargar()["agregados"], 1)


class PruebasMapaYAdmin(Escenario):
    def setUp(self):
        super().setUp()
        self.escribir([local("node/1", "Vet Patitas", telefono="+51 1 4445555", web="https://patitas.pe",
                             horario="Lu-Sá 09:00-20:00"),
                       local("way/2", "Pet Shop Cerrado", tipo="tienda", distrito="Surquillo"),
                       local("node/3", "Vet Rara", web="javascript:alert(1)")])
        self.cargar()
        with SessionLocal() as db:
            db.query(Lugar).filter(Lugar.osm_id == "way/2").update({"oculto": True})
            db.commit()

    def test_el_mapa_muestra_los_visibles_con_su_fuente(self):
        datos = self.entrar().get("/api/mapa").json()
        osm = {m["nombre"]: m for m in datos["marcadores"] if m.get("osm")}
        self.assertEqual(set(osm), {"Vet Patitas", "Vet Rara"}, "el oculto no aparece")
        vet = osm["Vet Patitas"]
        self.assertEqual((vet["capa"], vet["telefono"], vet["web"], vet["horario"]),
                         ("veterinarias", "+51 1 4445555", "https://patitas.pe", "Lu-Sá 09:00-20:00"))
        self.assertTrue(osm["Vet Rara"]["web"].startswith("https://"), "nunca un enlace javascript:")
        self.assertTrue(datos["registrar_negocio"].startswith("/ir/business"))
        self.assertFalse(any(m.get("perfil") for m in osm.values()), "sin perfil en Pawibook: no se resaltan")

    def test_pawi_los_encuentra_por_distrito(self):
        r = asistente._buscar({"tipo": "lugar", "categoria": "veterinaria", "texto": None, "distrito": "Miraflores"})
        self.assertEqual([x["nombre"] for x in r["resultados"]], ["Vet Patitas", "Vet Rara"])
        self.assertEqual(r["resultados"][0]["telefono"], "+51 1 4445555")
        ocultos = asistente._buscar({"tipo": "lugar", "categoria": "tienda", "texto": None, "distrito": None})
        self.assertEqual(ocultos["total"], 0)

    def test_el_admin_oculta_y_vuelve_a_mostrar(self):
        c = self.entrar()
        lid = self.lugares()["node/1"].id
        self.assertIn("Locales de OpenStreetMap (3, 1 oculto)", c.get("/admin").text)
        c.post(f"/admin/lugar/{lid}/eliminar")
        self.assertTrue(self.lugares()["node/1"].oculto, "se oculta, no se borra (volvería al arrancar)")
        c.post(f"/admin/lugar/{lid}/eliminar")
        self.assertFalse(self.lugares()["node/1"].oculto)


TARJETA_SOL = 'class="nombre" href="/p/vet-sol"'  # la tarjeta del negocio con perfil en los resultados


class PruebasBuscar(Escenario):
    """Buscar muestra, como el mapa, los lugares sin perfil después de los negocios con perfil en Pawibook."""

    def setUp(self):
        super().setUp()
        self.escribir([local("node/1", "Vet Patitas"), local("node/2", "Pet Shop Firulais", tipo="tienda"),
                       local("node/3", "Parque de Perros Kennedy", tipo="parque_canino"),
                       local("node/4", "Vet Lejana", lat=-12.30, lng=-76.95),
                       local("node/5", "Vet Cerrada")])
        self.cargar()
        with SessionLocal() as db:
            db.query(Lugar).filter(Lugar.osm_id == "node/5").update({"oculto": True})
            db.commit()

    def test_perfiles_primero_y_lugares_con_su_fuente(self):
        r = self.entrar().get("/buscar?tipo=entidad").text
        for nombre in ("Vet Patitas", "Pet Shop Firulais", "Parque de Perros Kennedy"):
            self.assertIn(nombre, r)
        self.assertIn(TARJETA_SOL, r)
        self.assertNotIn("Vet Cerrada", r, "lo que el admin ocultó tampoco sale en Buscar")
        self.assertLess(r.index(TARJETA_SOL), r.index("Vet Patitas"), "los registrados en Pawibook primero")
        self.assertIn("🐾 En Pawibook", r)
        self.assertIn("colaboradores de OpenStreetMap", r, "atribución obligatoria (ODbL)")
        self.assertIn("destination=-12.12,-77.03", r, "«Cómo llegar» a los lugares")
        self.assertNotIn("Vet Patitas", self.entrar().get("/buscar?tipo=mascota").text)
        self.assertNotIn("Vet Patitas", self.entrar().get("/buscar?tipo=entidad&pais=Chile").text)

    def test_filtros(self):
        c = self.entrar()
        r = c.get("/buscar?tipo=entidad&categoria=veterinaria").text
        self.assertIn("Vet Patitas", r)
        self.assertNotIn("Pet Shop Firulais", r)
        r = c.get("/buscar?tipo=entidad&categoria=parque").text
        self.assertIn("Parque de Perros Kennedy", r)
        self.assertNotIn(TARJETA_SOL, r, "los parques solo existen como lugares del mapa")
        r = c.get("/buscar?tipo=todos&q=firulais").text
        self.assertIn("Pet Shop Firulais", r)
        self.assertNotIn("Vet Patitas", r)
        r = c.get("/buscar?tipo=entidad&cerca=3").text
        self.assertIn("Vet Patitas", r)
        self.assertNotIn("Vet Lejana", r)

    def test_verificado_es_otra_marca(self):
        c = self.entrar()
        self.assertNotIn("✓ Verificado</span>", c.get("/buscar?tipo=entidad&q=sol").text)
        with SessionLocal() as db:
            db.get(Perfil, 2).verificada = True
            db.commit()
        r = c.get("/buscar?tipo=entidad&q=sol").text
        self.assertIn("🐾 En Pawibook", r)
        self.assertIn("✓ Verificado</span>", r)


if __name__ == "__main__":
    unittest.main()
