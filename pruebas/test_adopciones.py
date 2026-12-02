"""Pruebas de Adopciones (refugios y familias) y del catálogo de productos y servicios de los negocios.

- Solo refugios, centros de adopción y ONG publican mascotas; nadie toca las de otro negocio.
- Las familias postulan con sesión iniciada; el refugio recibe aviso y correo, y solo él ve los datos de contacto.
- Aceptar, no seleccionar, marcar como adoptada y retirar una solicitud avisan a quien corresponde.
- El catálogo es de cada negocio y se ve en su perfil público.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import io
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

import catalogos as cat  # noqa: E402
import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    Base, MascotaAdopcion, Notificacion, Perfil, Producto, SessionLocal, SolicitudAdopcion, Usuario, engine,
)

CLAVE = "ClaveSegura1"
HASH_CLAVE = utilidades.hash_password(CLAVE)
MENSAJE = "Vivimos en una casa con patio y tenemos tiempo para paseos diarios."


def imagen_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (135, 173, 86)).save(buf, "PNG")
    return buf.getvalue()


class Escenario(unittest.TestCase):
    """Ana tiene un refugio (con Chocolate en adopción), Beto una veterinaria, Carla una mascota y Dani nada."""

    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Refugio", email="ana@gmail.com", password_hash=HASH_CLAVE),
                Usuario(id=2, nombre="Beto Vet", email="beto@gmail.com", password_hash=HASH_CLAVE),
                Usuario(id=3, nombre="Carla Torres", email="carla@gmail.com", password_hash=HASH_CLAVE,
                        perfil_activo_id=3),
                Usuario(id=4, nombre="Dani Ruiz", email="dani@gmail.com", password_hash=HASH_CLAVE),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="entidad", handle="refugio-ana", nombre="Refugio Ana",
                       categoria="refugio", distrito="Chorrillos", lat=-12.17, lng=-77.01),
                Perfil(id=2, usuario_id=2, tipo="entidad", handle="vet-beto", nombre="Vet Beto",
                       categoria="veterinaria"),
                Perfil(id=3, usuario_id=3, tipo="mascota", handle="luna", nombre="Luna", especie="perro"),
            ])
            db.add(MascotaAdopcion(id=1, refugio_id=1, nombre="Chocolate", especie="perro", sexo="macho",
                                   estado="disponible"))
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

    def cliente(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        return c

    def entrar(self, email):
        c = self.cliente()
        r = c.post("/login", data={"email": email, "password": CLAVE}, follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:300])
        return c

    def postular(self, c, aid=1, telefono="+51 987 654 321", mensaje=MENSAJE):
        return c.post(f"/adopciones/{aid}/solicitar", data={"telefono": telefono, "mensaje": mensaje},
                      follow_redirects=False)

    def solicitudes(self):
        with SessionLocal() as db:
            return {s.usuario_id: s.estado for s in db.query(SolicitudAdopcion)}


class PruebasAdopciones(Escenario):
    # ------------------------------------------------------------ zona pública
    def test_la_zona_de_adopciones_es_publica(self):
        c = self.cliente()
        r = c.get("/adopciones")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Chocolate", r.text)
        ficha = c.get("/adopciones/1")
        self.assertEqual(ficha.status_code, 200)
        self.assertIn("/login?next=/adopciones/1", ficha.text, "sin sesión invita a entrar para postular")
        self.assertEqual(c.get("/adopciones/999").status_code, 404)
        perfil = c.get("/p/refugio-ana")
        self.assertIn("Buscan familia", perfil.text)
        self.assertIn("/adopciones/1", perfil.text)

    def test_sin_sesion_no_se_puede_postular(self):
        r = self.postular(self.cliente())
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/login"))
        self.assertEqual(self.solicitudes(), {})

    # ------------------------------------------------------------ publicar (refugios)
    def test_el_refugio_publica_una_mascota_con_foto(self):
        c = self.entrar("ana@gmail.com")
        r = c.post("/business/adopciones/nueva", follow_redirects=False,
                   data={"nombre": "Nala", "especie": "gato", "sexo": "hembra", "anios": "0", "meses": "8",
                         "tamano": "pequeno", "vacunado": "1", "descripcion": "Juguetona y curiosa."},
                   files={"foto": ("nala.png", imagen_png(), "image/png")})
        self.assertEqual(r.status_code, 303, r.text[:300])
        self.assertEqual(r.headers["location"], "/business/adopciones")
        with SessionLocal() as db:
            a = db.query(MascotaAdopcion).filter(MascotaAdopcion.nombre == "Nala").one()
            self.assertEqual((a.refugio_id, a.estado, a.edad_meses, a.vacunado, a.esterilizado),
                             (1, "disponible", 8, True, False))
            self.assertTrue(a.foto.startswith("/uploads/adopciones/") and a.foto.endswith(".webp"))
            aid, foto = a.id, a.foto
        archivo = os.path.join(utilidades.UPLOADS_DIR, foto[len("/uploads/"):])
        self.assertTrue(os.path.isfile(archivo))
        gatos = self.cliente().get("/adopciones?especie=gato")
        self.assertIn("Nala", gatos.text)
        self.assertNotIn("Chocolate", gatos.text, "el filtro por especie funciona")
        self.assertEqual(c.post(f"/business/adopciones/{aid}/eliminar", follow_redirects=False).status_code, 303)
        self.assertFalse(os.path.exists(archivo), "al quitarla se borra su foto")
        with SessionLocal() as db:
            self.assertIsNone(db.get(MascotaAdopcion, aid))

    def test_solo_refugios_centros_y_ong_publican_adopciones(self):
        c = self.entrar("beto@gmail.com")
        r = c.post("/business/adopciones/nueva", data={"nombre": "Firulais", "especie": "perro"},
                   follow_redirects=False)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(c.get("/business/adopciones/nueva", follow_redirects=False).headers["location"],
                         "/business/adopciones")
        self.assertIn("refugios, centros de adopción y ONG", c.get("/business/adopciones").text)
        with SessionLocal() as db:
            self.assertEqual(db.query(MascotaAdopcion).count(), 1)

    def test_un_negocio_no_toca_las_adopciones_de_otro(self):
        self.assertEqual(self.postular(self.entrar("carla@gmail.com")).status_code, 303)
        c = self.entrar("beto@gmail.com")
        intentos = [
            c.get("/business/adopciones/1/editar"),
            c.post("/business/adopciones/1/editar", data={"nombre": "Hackeado", "especie": "perro"}),
            c.post("/business/adopciones/1/estado", data={"estado": "adoptado"}),
            c.post("/business/adopciones/1/eliminar"),
            c.post("/business/solicitudes/1/responder", data={"accion": "rechazar"}),
        ]
        self.assertEqual([r.status_code for r in intentos], [404] * 5)
        with SessionLocal() as db:
            a = db.get(MascotaAdopcion, 1)
            self.assertEqual((a.nombre, a.estado), ("Chocolate", "disponible"))
        self.assertEqual(self.solicitudes(), {3: "nueva"})

    # ------------------------------------------------------------ postular (familias)
    def test_la_familia_postula_y_el_refugio_recibe_aviso_y_correo(self):
        c = self.entrar("carla@gmail.com")
        sin_telefono = self.postular(c, telefono="12")
        self.assertEqual(sin_telefono.status_code, 400)
        self.assertIn("teléfono", sin_telefono.text)
        self.assertIn(MENSAJE, sin_telefono.text, "no se pierde lo que escribió")
        self.assertEqual(self.postular(c, mensaje="Hola").status_code, 400)
        self.assertEqual(self.solicitudes(), {})

        r = self.postular(c)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/adopciones/1"))
        self.assertEqual(self.solicitudes(), {3: "nueva"})
        with SessionLocal() as db:
            n = db.query(Notificacion).filter(Notificacion.perfil_id == 1).one()
            self.assertIn("Carla Torres quiere adoptar a Chocolate", n.texto)
            self.assertTrue(n.enlace.startswith("/business/adopciones"))
        self.assertEqual(len(self.correos), 1)
        self.assertEqual(self.correos[0][0], "ana@gmail.com")
        self.assertIn("Chocolate", self.correos[0][1])

        self.postular(c)  # la segunda vez no duplica
        self.assertEqual(len(self.solicitudes()), 1)
        mias = c.get("/adopciones?tab=solicitudes")
        self.assertIn("Chocolate", mias.text)
        self.assertIn(cat.ESTADOS_SOLICITUD["nueva"], mias.text)

    def test_el_refugio_no_postula_a_sus_mascotas_ni_se_postula_si_no_esta_disponible(self):
        propia = self.postular(self.entrar("ana@gmail.com"))
        self.assertEqual(propia.status_code, 400)
        self.assertIn("tu propio refugio", propia.text)
        with SessionLocal() as db:
            db.get(MascotaAdopcion, 1).estado = "reservado"
            db.commit()
        tarde = self.postular(self.entrar("carla@gmail.com"))
        self.assertEqual(tarde.status_code, 400)
        self.assertEqual(self.solicitudes(), {})

    def test_los_datos_de_contacto_solo_los_ve_el_refugio(self):
        self.assertEqual(self.postular(self.entrar("carla@gmail.com")).status_code, 303)
        for email, ruta in (("dani@gmail.com", "/adopciones/1"), ("beto@gmail.com", "/business/adopciones")):
            pagina = self.entrar(email).get(ruta).text
            self.assertNotIn("987 654 321", pagina, email)
            self.assertNotIn("carla@gmail.com", pagina, email)
        refugio = self.entrar("ana@gmail.com").get("/business/adopciones").text
        self.assertIn("987 654 321", refugio)
        self.assertIn("carla@gmail.com", refugio)
        self.assertIn(MENSAJE, refugio)

    def test_limite_de_solicitudes_por_hora(self):
        with SessionLocal() as db:
            for i in range(main.LIMITE_SOLICITUDES_HORA):
                db.add(MascotaAdopcion(refugio_id=1, nombre=f"Perrito {i}", especie="perro"))
            db.commit()
            ids = [a.id for a in db.query(MascotaAdopcion).order_by(MascotaAdopcion.id)]
        c = self.entrar("carla@gmail.com")
        codigos = [self.postular(c, aid).status_code for aid in ids]
        self.assertEqual(codigos[:-1], [303] * main.LIMITE_SOLICITUDES_HORA)
        self.assertEqual(codigos[-1], 429)

    def test_retirar_una_solicitud(self):
        self.assertEqual(self.postular(self.entrar("carla@gmail.com")).status_code, 303)
        self.assertEqual(self.entrar("dani@gmail.com").post("/adopciones/solicitud/1/retirar").status_code, 404,
                         "nadie retira la solicitud de otra persona")
        r = self.entrar("carla@gmail.com").post("/adopciones/solicitud/1/retirar", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.solicitudes(), {})
        with SessionLocal() as db:
            self.assertEqual(db.query(Notificacion).filter(Notificacion.perfil_id == 1).count(), 0)

    # ------------------------------------------------------------ responder (refugio)
    def test_aceptar_y_marcar_como_adoptado_avisa_a_todos(self):
        self.assertEqual(self.postular(self.entrar("carla@gmail.com")).status_code, 303)
        self.assertEqual(self.postular(self.entrar("dani@gmail.com")).status_code, 303)
        self.correos.clear()
        ana = self.entrar("ana@gmail.com")
        with SessionLocal() as db:
            de_carla = db.query(SolicitudAdopcion).filter(SolicitudAdopcion.usuario_id == 3).one().id
        r = ana.post(f"/business/solicitudes/{de_carla}/responder", data={"accion": "aceptar"},
                     follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            self.assertEqual(db.get(MascotaAdopcion, 1).estado, "reservado", "aceptar la deja «en proceso»")
            aviso = db.query(Notificacion).filter(Notificacion.perfil_id == 3).one()
            self.assertIn("aceptó tu solicitud", aviso.texto)
        self.assertEqual([x[0] for x in self.correos], ["carla@gmail.com"])
        self.assertIn("aceptó", self.correos[0][1])

        ana.post("/business/adopciones/1/estado", data={"estado": "adoptado"})
        self.assertEqual(self.solicitudes(), {3: "aceptada", 4: "cerrada"})
        with SessionLocal() as db:
            self.assertIsNotNone(db.get(MascotaAdopcion, 1).adoptado_en)
        publico = self.cliente()
        self.assertIn("Chocolate", publico.get("/adopciones?tab=adoptados").text)
        self.assertNotIn("Chocolate", publico.get("/adopciones").text)

    def test_no_seleccionar_avisa_con_amabilidad(self):
        self.assertEqual(self.postular(self.entrar("dani@gmail.com")).status_code, 303)
        self.correos.clear()
        r = self.entrar("ana@gmail.com").post("/business/solicitudes/1/responder", data={"accion": "rechazar"},
                                               follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.solicitudes(), {4: "rechazada"})
        with SessionLocal() as db:
            self.assertEqual(db.get(MascotaAdopcion, 1).estado, "disponible")
        self.assertEqual([x[0] for x in self.correos], ["dani@gmail.com"], "Dani no tiene mascotas: le llega el correo")

    def test_borrar_el_refugio_borra_sus_adopciones_solicitudes_y_catalogo(self):
        self.assertEqual(self.postular(self.entrar("carla@gmail.com")).status_code, 303)
        ana = self.entrar("ana@gmail.com")
        ana.post("/business/catalogo/guardar", data={"nombre": "Calendario solidario", "disponible": "1"})
        r = ana.post("/business/perfil/1/eliminar", data={"confirmar": "Refugio Ana"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            self.assertEqual((db.query(MascotaAdopcion).count(), db.query(SolicitudAdopcion).count(),
                              db.query(Producto).count()), (0, 0, 0))


class PruebasCatalogo(Escenario):
    """Beto (veterinaria) arma su catálogo; Ana (refugio) intenta tocarlo."""

    def test_catalogo_del_negocio_en_su_perfil_publico(self):
        beto = self.entrar("beto@gmail.com")
        r = beto.post("/business/catalogo/guardar", follow_redirects=False,
                      data={"tipo": "servicio", "nombre": "Consulta general " + "x" * 300, "precio": "S/ 60",
                            "descripcion": "Evaluación completa.", "disponible": "1"})
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            pr = db.query(Producto).one()
            self.assertEqual((pr.perfil_id, pr.tipo, len(pr.nombre), pr.precio, pr.moneda),
                             (2, "servicio", 120, "60", "PEN"), "soles por defecto; el símbolo se guarda aparte")
        publico = self.cliente().get("/p/vet-beto").text
        self.assertIn("Productos y servicios", publico)
        self.assertIn("S/ 60", publico)
        self.assertNotIn("S/ S/", publico)
        vacio = beto.post("/business/catalogo/guardar", data={"nombre": " "})
        self.assertEqual(vacio.status_code, 400)

    def test_moneda_del_precio(self):
        beto = self.entrar("beto@gmail.com")
        self.assertIn('<option value="PEN" data-simbolo="S/" selected>', beto.get("/business/catalogo").text)
        for nombre, precio, moneda in [("Collar importado", "$25.50", "USD"), ("Correa", "Desde 30", "PEN"),
                                       ("Voluntariado", "Gratis", "EUR"), ("Juguete", "15", "XYZ")]:
            r = beto.post("/business/catalogo/guardar", follow_redirects=False,
                          data={"nombre": nombre, "precio": precio, "moneda": moneda, "disponible": "1"})
            self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            guardados = {p.nombre: (p.precio, p.moneda) for p in db.query(Producto).all()}
        self.assertEqual(guardados, {"Collar importado": ("25.50", "USD"), "Correa": ("Desde 30", "PEN"),
                                     "Voluntariado": ("Gratis", "EUR"), "Juguete": ("15", "PEN")},
                         "una moneda que no existe pasa a soles")
        publico = self.cliente().get("/p/vet-beto").text
        for texto in ("US$ 25.50", "Desde S/ 30", "Gratis", "S/ 15"):
            self.assertIn(texto, publico)
        editar = beto.get("/business/catalogo?editar=1").text
        self.assertIn('<option value="USD" data-simbolo="US$" selected>', editar, "al editar conserva la moneda")

    def test_precios_viejos_pierden_el_simbolo_escrito(self):
        import migrar_bd
        with SessionLocal() as db:
            db.add_all([Producto(id=1, perfil_id=2, nombre="Consulta", precio="S/ 60"),
                        Producto(id=2, perfil_id=2, nombre="Baño", precio="Desde S/. 25"),
                        Producto(id=3, perfil_id=2, nombre="Collar", precio="US$ 20"),
                        Producto(id=4, perfil_id=2, nombre="Voluntariado", precio="Gratis")])
            db.commit()
        self.assertEqual(migrar_bd.separar_monedas(), 2)
        self.assertEqual(migrar_bd.separar_monedas(), 0, "idempotente")
        with SessionLocal() as db:
            self.assertEqual([db.get(Producto, i).precio for i in (1, 2, 3, 4)], ["60", "Desde 25", "US$ 20", "Gratis"])
        publico = self.cliente().get("/p/vet-beto").text
        for texto in ("S/ 60", "Desde S/ 25", "US$ 20"):
            self.assertIn(texto, publico)

    def test_catalogo_ajeno_no_se_toca(self):
        beto = self.entrar("beto@gmail.com")
        beto.post("/business/catalogo/guardar", data={"nombre": "Vacuna", "precio": "S/ 45", "disponible": "1"})
        ana = self.entrar("ana@gmail.com")
        intentos = [
            ana.post("/business/catalogo/guardar", data={"id": "1", "nombre": "Hackeado"}),
            ana.post("/business/catalogo/1/disponible"),
            ana.post("/business/catalogo/1/eliminar"),
        ]
        self.assertEqual([r.status_code for r in intentos], [404] * 3)
        self.assertNotIn("Vacuna", ana.get("/business/catalogo?editar=1").text)
        with SessionLocal() as db:
            pr = db.get(Producto, 1)
            self.assertEqual((pr.nombre, pr.disponible), ("Vacuna", True))
        self.assertEqual(beto.post("/business/catalogo/1/disponible", follow_redirects=False).status_code, 303)
        self.assertEqual(beto.post("/business/catalogo/1/eliminar", follow_redirects=False).status_code, 303)
        with SessionLocal() as db:
            self.assertEqual(db.query(Producto).count(), 0)

    def test_catalogo_tiene_tope(self):
        beto = self.entrar("beto@gmail.com")
        with patch.object(cat, "MAX_PRODUCTOS", 2):
            for i in range(3):
                beto.post("/business/catalogo/guardar", data={"nombre": f"Producto {i}", "disponible": "1"})
        with SessionLocal() as db:
            self.assertEqual(db.query(Producto).count(), 2)

    def test_catalogo_rechaza_otros_origenes(self):
        beto = self.entrar("beto@gmail.com")
        r = beto.post("/business/catalogo/guardar", data={"nombre": "Promo"},
                      headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        with SessionLocal() as db:
            self.assertEqual(db.query(Producto).count(), 0)


if __name__ == "__main__":
    unittest.main()
