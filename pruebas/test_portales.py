"""Pruebas de los dos portales: Pawibook (familias) y Pawibook Negocios.

- Con un solo host (p. ej. ngrok gratis) Negocios vive en /business.
- Con host propio (business.localhost, business.pawibook.com) tiene su URL y las rutas se ven sin prefijo.
- Al saltar de un portal a otro se usa un pase firmado de un solo uso.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import os
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import portales  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    Anuncio, Base, Comentario, Notificacion, Perfil, Publicacion, SessionLocal, Usuario, engine,
)

CLAVE = "ClaveSegura1"
HASH_CLAVE = utilidades.hash_password(CLAVE)
PERSONAS = "http://localhost:8001"
NEGOCIOS = "http://business.localhost:8001"


class PruebasPortales(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", password_hash=HASH_CLAVE, perfil_activo_id=2),
                Usuario(id=2, nombre="Beto", email="beto@gmail.com", password_hash=HASH_CLAVE),
                Usuario(id=3, nombre="Carla", email="carla@gmail.com", password_hash=HASH_CLAVE),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="rocky", nombre="Rocky", especie="perro"),
                Perfil(id=2, usuario_id=1, tipo="entidad", handle="vete-ana", nombre="Vete Ana", categoria="veterinaria"),
                Perfil(id=3, usuario_id=2, tipo="entidad", handle="tienda-beto", nombre="Tienda Beto", categoria="tienda"),
                Perfil(id=4, usuario_id=3, tipo="mascota", handle="luna", nombre="Luna", especie="gato"),
            ])
            db.add(Anuncio(id=1, perfil_id=2, tipo="comercial", categoria="promocion", titulo="Baño gratis",
                           estado="pendiente"))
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

    def cliente(self, base="http://testserver"):
        c = TestClient(main.app, base_url=base)
        self.addCleanup(c.close)
        return c

    def entrar(self, c, email="ana@gmail.com", ruta="/login"):
        r = c.post(ruta, data={"email": email, "password": CLAVE}, follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:300])
        return r

    # ------------------------------------------------------------ un solo host: /business
    def test_un_solo_host_negocios_en_su_ruta(self):
        c = self.cliente()
        landing = c.get("/business/")
        self.assertEqual(landing.status_code, 200)
        self.assertIn("Pawibook Negocios", landing.text)
        self.assertIn("te encuentren", landing.text)
        self.assertIn('href="/business/registro"', landing.text)
        familias = c.get("/")
        self.assertIn("Pawibook Negocios", familias.text, "la portada de familias enlaza a Negocios")
        self.assertIn("/ir/business", familias.text)

    def test_misma_sesion_en_un_solo_host(self):
        c = self.cliente()
        self.entrar(c)
        panel = c.get("/business/")
        self.assertEqual(panel.status_code, 200)
        self.assertIn("Vete Ana", panel.text)
        self.assertIn("Seguidores", panel.text)
        ir = c.get("/ir/business?a=/anuncios", follow_redirects=False)
        self.assertEqual(ir.headers["location"], "/business/anuncios", "mismo host: sin pase")

    # ------------------------------------------------------------ host propio
    def test_host_propio_rutas_limpias(self):
        n = self.cliente(NEGOCIOS)
        landing = n.get("/")
        self.assertEqual(landing.status_code, 200)
        self.assertIn("Pawibook Negocios", landing.text)
        self.assertIn('href="/registro"', landing.text, "en su host los enlaces no llevan /business")
        con_prefijo = n.get("/business/anuncios?x=1", follow_redirects=False)
        self.assertEqual(con_prefijo.status_code, 308)
        self.assertEqual(con_prefijo.headers["location"], "/anuncios?x=1")
        login = n.get("/login")
        self.assertIn("Entra a tu panel", login.text)
        self.assertIn('action="/login"', login.text)
        self.assertEqual(n.get("/static/css/pawibook.css").status_code, 200, "los archivos estáticos son comunes")

    def test_pagina_de_familias_en_host_de_negocios_redirige(self):
        n = self.cliente(NEGOCIOS)
        r = n.get("/p/rocky?ver=1", follow_redirects=False)
        self.assertEqual(r.status_code, 307)
        self.assertEqual(r.headers["location"], f"{PERSONAS}/p/rocky?ver=1")

    def test_login_en_negocios_lleva_al_panel(self):
        n = self.cliente(NEGOCIOS)
        r = self.entrar(n)
        self.assertEqual(r.headers["location"], "/")
        panel = n.get("/")
        self.assertIn("Vete Ana", panel.text)
        self.assertIn("Completa tu perfil", panel.text)
        familias = self.cliente(PERSONAS)
        self.assertEqual(familias.get("/cuenta", follow_redirects=False).status_code, 303,
                         "cada host tiene su cookie: entrar a Negocios no abre la sesión de familias")

    def test_url_propia_configurada(self):
        with patch.dict(os.environ, {"PAWIBOOK_URL_NEGOCIOS": "https://business.pawibook.com"}):
            c = self.cliente()
            r = c.get("/business/anuncios", follow_redirects=False)
            self.assertEqual(r.status_code, 307)
            self.assertEqual(r.headers["location"], "https://business.pawibook.com/anuncios")
            self.assertTrue(portales.es_host_negocios("business.pawibook.com"))
            self.assertEqual(main.url_publica_negocios(), "https://business.pawibook.com")
        self.assertTrue(main.url_publica_negocios().endswith("/business"), "sin URL propia: /business")

    # ------------------------------------------------------------ pase entre portales
    def test_pase_abre_la_sesion_en_el_otro_portal(self):
        c = self.cliente(PERSONAS)
        self.entrar(c)
        ir = c.get("/ir/business?a=/anuncios", follow_redirects=False)
        self.assertEqual(ir.status_code, 303)
        destino = urlsplit(ir.headers["location"])
        self.assertEqual(f"{destino.scheme}://{destino.netloc}", NEGOCIOS)
        self.assertEqual(destino.path, "/entrar")
        pase = parse_qs(destino.query)["pase"][0]
        n = self.cliente(NEGOCIOS)
        entrada = n.get(f"/entrar?pase={pase}", follow_redirects=False)
        self.assertEqual(entrada.headers["location"], "/anuncios", "llega a la página pedida y sin el pase")
        self.assertIn("Anuncios de Vete Ana", n.get("/anuncios").text)
        otro = self.cliente(NEGOCIOS)
        otro.get(f"/entrar?pase={pase}")
        self.assertEqual(otro.get("/anuncios", follow_redirects=False).status_code, 303, "el pase es de un solo uso")

    def test_pase_vencido_de_otra_ip_o_tras_cambiar_la_contrasena(self):
        n = self.cliente(NEGOCIOS)

        def entra(pase):
            n.cookies.clear()
            n.get(f"/entrar?pase={pase}")
            return n.get("/anuncios", follow_redirects=False).status_code == 200

        self.assertFalse(entra(portales.crear_pase(1, 0, "1.2.3.4", "/anuncios")), "otra IP")
        with patch.object(portales, "SEGUNDOS_PASE", -1):
            self.assertFalse(entra(portales.crear_pase(1, 0, "testclient", "/anuncios")), "vencido")
        pase = portales.crear_pase(1, 0, "testclient", "/anuncios")
        with SessionLocal() as db:
            db.get(Usuario, 1).version_sesion = 1
            db.commit()
        self.assertFalse(entra(pase), "después de cambiar la contraseña los pases anteriores no sirven")
        self.assertFalse(entra("pase-inventado"))
        self.assertTrue(entra(portales.crear_pase(1, 1, "testclient", "/anuncios")))

    def test_pase_no_permite_saltar_a_otro_dominio(self):
        n = self.cliente(NEGOCIOS)
        r = n.get(f"/entrar?pase={portales.crear_pase(1, 0, 'testclient', '//evil.example')}", follow_redirects=False)
        self.assertEqual(r.headers["location"], "/")

    def test_ir_sin_sesion_lleva_a_la_portada_del_otro_portal(self):
        c = self.cliente(PERSONAS)
        r = c.get("/ir/business", follow_redirects=False)
        self.assertEqual(r.headers["location"], f"{NEGOCIOS}/")
        n = self.cliente(NEGOCIOS)
        r = n.get("/ir/personas?a=/perdidos", follow_redirects=False)
        self.assertEqual(r.headers["location"], f"{PERSONAS}/perdidos")

    # ------------------------------------------------------------ separación de funciones
    def test_familias_solo_trabaja_con_mascotas(self):
        c = self.cliente()
        self.entrar(c)
        inicio = c.get("/")
        self.assertEqual(inicio.status_code, 200)
        self.assertIn('action="/perfil/activar/1"', inicio.text)
        self.assertNotIn('action="/perfil/activar/2"', inicio.text, "el negocio no aparece como perfil de familias")
        r = c.get("/perfil/nuevo?tipo=entidad&categoria=restaurante", follow_redirects=False)
        self.assertEqual(r.headers["location"], "/ir/business?a=/perfil/nuevo%3Fcategoria%3Drestaurante")
        self.assertEqual(c.get("/perfil/2/editar", follow_redirects=False).headers["location"],
                         "/ir/business?a=/perfil/2/editar")
        creado = c.post("/perfil/nuevo", data={"tipo": "entidad", "nombre": "Michi", "especie": "gato"},
                        follow_redirects=False)
        self.assertEqual(creado.status_code, 303, creado.text[:300])
        with SessionLocal() as db:
            self.assertEqual(db.query(Perfil).filter(Perfil.nombre == "Michi").one().tipo, "mascota")

    def test_anuncios_se_gestionan_en_negocios(self):
        c = self.cliente()
        self.entrar(c)
        r = c.get("/anuncios", follow_redirects=False)
        self.assertEqual(r.headers["location"], "/ir/business?a=/anuncios")
        pagina = c.get("/anuncios")
        self.assertIn("Anuncios de Vete Ana", pagina.text)
        self.assertIn('action="/business/anuncios/nuevo"', pagina.text)
        self.assertIn(c.post("/anuncios/nuevo", data={"titulo": "x"}).status_code, (404, 405))
        nuevo = c.post("/business/anuncios/nuevo", data={"categoria": "servicio", "titulo": "Vacunas", "duracion": "semana"},
                       follow_redirects=False)
        self.assertEqual(nuevo.status_code, 303)
        with SessionLocal() as db:
            self.assertEqual(db.query(Anuncio).filter(Anuncio.titulo == "Vacunas").one().estado, "pendiente")

    def test_no_se_gestiona_un_negocio_ajeno(self):
        c = self.cliente()
        self.entrar(c, "beto@gmail.com")
        for ruta in ("/business/perfil/2/editar",):
            self.assertEqual(c.get(ruta).status_code, 404)
        self.assertEqual(c.post("/business/activar/2").status_code, 404)
        self.assertEqual(c.post("/business/anuncios/1/eliminar").status_code, 404)
        self.assertEqual(c.post("/business/perfil/2/eliminar", data={"confirmar": "Vete Ana"}).status_code, 404)
        with SessionLocal() as db:
            self.assertIsNotNone(db.get(Anuncio, 1))
            self.assertIsNotNone(db.get(Perfil, 2))

    def test_publicar_y_responder_como_negocio(self):
        c = self.cliente()
        self.entrar(c)
        r = c.post("/business/publicar", data={"texto": "Campaña de vacunas este sábado"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            post = db.query(Publicacion).one()
            self.assertEqual(post.perfil_id, 2, "se publica como el negocio, no como la mascota")
            db.add(Comentario(publicacion_id=post.id, perfil_id=4, texto="¿A qué hora?"))
            db.commit()
            pid = post.id
        self.assertEqual(c.post(f"/business/publicacion/{pid}/responder", data={"texto": "Desde las 9"},
                                follow_redirects=False).status_code, 303)
        with SessionLocal() as db:
            respuesta = db.query(Comentario).filter(Comentario.texto == "Desde las 9").one()
            self.assertEqual(respuesta.perfil_id, 2)
            self.assertEqual(db.query(Notificacion).filter(Notificacion.perfil_id == 4).count(), 1,
                             "quien comentó recibe el aviso")
        b = self.cliente()
        self.entrar(b, "beto@gmail.com")
        self.assertEqual(b.post(f"/business/publicacion/{pid}/responder", data={"texto": "spam"}).status_code, 404)

    def test_notificaciones_de_cada_portal(self):
        with SessionLocal() as db:
            db.add_all([Notificacion(perfil_id=2, tipo="seguidor", texto="Luna empezó a seguir a tu veterinaria."),
                        Notificacion(perfil_id=1, tipo="like", texto="A Luna le gusta la foto de Rocky.")])
            db.commit()
        c = self.cliente()
        self.entrar(c)
        familias = c.get("/notificaciones").text
        self.assertIn("A Luna le gusta la foto de Rocky.", familias)
        self.assertNotIn("seguir a tu veterinaria", familias)
        panel = c.get("/business/").text
        self.assertIn("seguir a tu veterinaria", panel)
        self.assertNotIn("la foto de Rocky", panel)

    def test_registro_desde_negocios(self):
        c = self.cliente()
        r = c.post("/business/registro", data={"nombre": "Dani", "email": "dani@gmail.com", "password": CLAVE,
                                               "password2": CLAVE}, follow_redirects=False)
        self.assertEqual(r.headers["location"], "/business/verificar/pendiente", "primero confirma su correo")
        self.assertIn("perfil de tu negocio", self.correos[-1][2], "el correo habla de su negocio")
        enlace = re.search(r"(/verificar\?token=\S+)", self.correos[-1][3]).group(1)
        r = c.get(enlace, follow_redirects=False)  # mismo host: Negocios vive en /business
        self.assertEqual(r.headers["location"], "/business/perfil/nuevo?bienvenida=1", "y llega a Negocios")
        formulario = c.get(r.headers["location"]).text
        self.assertIn("Crea el perfil de tu negocio", formulario)
        creado = c.post("/business/perfil/nuevo", data={"nombre": "Peluquería Dani", "categoria": "grooming"},
                        follow_redirects=False)
        self.assertEqual(creado.headers["location"], "/business/")
        self.assertIn("Peluquería Dani", c.get("/business/").text)
        with SessionLocal() as db:
            self.assertEqual(db.query(Perfil).filter(Perfil.nombre == "Peluquería Dani").one().tipo, "entidad")

    def test_cuenta_solo_de_negocio_en_el_portal_de_familias(self):
        c = self.cliente()
        self.entrar(c, "beto@gmail.com")
        r = c.get("/")
        self.assertIn("Ir a mis negocios", r.text, "se le ofrece ir a Negocios o crear su mascota")

    def test_post_de_otro_sitio_en_host_de_negocios(self):
        n = self.cliente(NEGOCIOS)
        self.entrar(n)
        self.assertEqual(n.post("/publicar", data={"texto": "x"}, headers={"Origin": "https://evil.example"}).status_code,
                         403)
        ok = n.post("/publicar", data={"texto": "Hola"}, headers={"Origin": NEGOCIOS}, follow_redirects=False)
        self.assertEqual(ok.status_code, 303)
        self.assertEqual(ok.headers["location"], "/publicaciones")

    def test_enlaces_guardados_con_la_ruta_antigua_se_actualizan(self):
        import migrar_bd
        with SessionLocal() as db:
            db.add_all([Notificacion(perfil_id=2, tipo="anuncio", texto="a", enlace="/negocios/anuncios"),
                        Notificacion(perfil_id=2, tipo="anuncio", texto="b", enlace="/negocios"),
                        Notificacion(perfil_id=1, tipo="like", texto="c", enlace="/negocios-del-barrio"),
                        Notificacion(perfil_id=1, tipo="like", texto="d", enlace="/p/rocky")])
            db.commit()
        self.assertEqual(migrar_bd.actualizar_enlaces(), 2)
        self.assertEqual(migrar_bd.actualizar_enlaces(), 0, "una segunda vez no cambia nada")
        with SessionLocal() as db:
            enlaces = {n.texto: n.enlace for n in db.query(Notificacion)}
        self.assertEqual(enlaces, {"a": "/business/anuncios", "b": "/business",
                                   "c": "/negocios-del-barrio", "d": "/p/rocky"})


class PruebasProduccion(unittest.TestCase):
    """Lo que solo pasa en Azure: proxy delante, www, sondas de salud y configuración obligatoria."""

    def setUp(self):
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        self._parche = patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))
        self._parche.start()

    def tearDown(self):
        self._parche.stop()

    def test_sonda_de_salud(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.get("/salud").json(), {"ok": True})
        n = TestClient(main.app, base_url=NEGOCIOS)
        self.addCleanup(n.close)
        self.assertEqual(n.get("/salud").status_code, 200, "también en el host de Negocios")

    def test_www_redirige_al_dominio_principal(self):
        c = TestClient(main.app, base_url="https://www.pawibook.example")
        self.addCleanup(c.close)
        r = c.get("/mapa?capa=parques", follow_redirects=False)
        self.assertEqual(r.status_code, 301)
        self.assertEqual(r.headers["location"], "https://pawibook.example/mapa?capa=parques")

    def test_ip_real_detras_del_proxy_de_azure(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        with patch.dict(os.environ, {"PAWIBOOK_PROXY": "azure"}):
            codigos = [c.post("/login", data={"email": f"x{i}@gmail.com", "password": "x"},
                              headers={"X-Forwarded-For": f"10.0.0.{i}, 203.0.113.9"}).status_code for i in range(6)]
            self.assertEqual(codigos[-1], 429, "la IP inventada (primera) no sirve para saltarse el límite")
            otra = c.post("/login", data={"email": "y@gmail.com", "password": "x"},
                          headers={"X-Forwarded-For": "203.0.113.10"})
            self.assertEqual(otra.status_code, 401, "otra IP real no queda bloqueada")

    def test_produccion_no_arranca_sin_configuracion(self):
        import produccion
        with patch.dict(os.environ, {v: "" for v in produccion.OBLIGATORIAS}):
            self.assertEqual(set(produccion.configuracion_incompleta()), set(produccion.OBLIGATORIAS))
        completas = {v: "x" * 40 for v in produccion.OBLIGATORIAS}
        with patch.dict(os.environ, completas):
            self.assertEqual(produccion.configuracion_incompleta(), [])
        with patch.dict(os.environ, {**completas, "PAWIBOOK_DATABASE_URL": "sqlite:///x.db"}):
            self.assertTrue(produccion.configuracion_incompleta(), "en Azure no se permite SQLite")


if __name__ == "__main__":
    unittest.main()
