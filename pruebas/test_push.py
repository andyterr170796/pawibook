"""Pruebas de las notificaciones push del navegador (push.py): activarlas pide sesión, cada portal tiene su
suscripción, los avisos llegan a todos los dueños de la mascota (menos a quien hizo la acción), el chat de la
familia avisa a los demás, las suscripciones vencidas y las de una sesión cerrada se borran, y los recordatorios
del calendario se crean aunque la persona no abra Pawibook.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import os
import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import push  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    Base, DuenoMascota, Evento, Notificacion, Perfil, Publicacion, SessionLocal, SuscripcionPush, Usuario, engine,
)

CLAVE = "ClaveSegura1"
HASH = utilidades.hash_password(CLAVE)
NEGOCIOS = "http://business.localhost:8001"
CLAVES_VAPID = {"PAWIBOOK_VAPID_PUBLICA": "BPublicaDePrueba", "PAWIBOOK_VAPID_PRIVADA": "privada-de-prueba"}


def suscripcion(n, endpoint=None):
    return {"endpoint": endpoint or f"https://fcm.googleapis.com/fcm/send/navegador-{n}",
            "keys": {"p256dh": f"clave-{n}", "auth": f"auth-{n}"}}


class HiloInmediato:
    """En las pruebas el envío corre en el momento (sin hilo) para poder revisarlo."""

    def __init__(self, target, args=(), **_):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class PruebasPush(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                # Ana administra a Luna (Beto es el otro dueño) y tiene a Toby, que es su mascota activa
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", password_hash=HASH, perfil_activo_id=3),
                Usuario(id=2, nombre="Beto Ruiz", email="beto@gmail.com", password_hash=HASH, perfil_activo_id=1),
                Usuario(id=3, nombre="Carla Díaz", email="carla@gmail.com", password_hash=HASH, perfil_activo_id=2),
                Usuario(id=4, nombre="Dani Paz", email="dani@gmail.com", password_hash=HASH),
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="gato"),
                Perfil(id=2, usuario_id=3, tipo="mascota", handle="rocky", nombre="Rocky", especie="perro"),
                Perfil(id=3, usuario_id=1, tipo="mascota", handle="toby", nombre="Toby", especie="perro"),
                Perfil(id=4, usuario_id=4, tipo="entidad", handle="vete", nombre="Vete Sur", categoria="veterinaria"),
            ])
            db.commit()
            db.add_all([
                DuenoMascota(perfil_id=1, usuario_id=2),
                Publicacion(id=1, perfil_id=1, texto="Siesta"),
                Publicacion(id=2, perfil_id=4, texto="Campaña de vacunas"),
            ])
            db.commit()
        ajustar_secuencias()
        self.enviados = []
        self._parches = [
            patch.dict(os.environ, CLAVES_VAPID),
            patch.object(push, "threading", SimpleNamespace(Thread=HiloInmediato)),
            patch.object(push, "_entregar", side_effect=lambda destinos, datos: self.enviados.append((destinos, datos))),
            patch.object(main.correos, "enviar_en_segundo_plano", lambda *a: None),
            patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0)),
        ]
        for p in self._parches:
            p.start()

    def tearDown(self):
        for p in self._parches:
            p.stop()
        engine.dispose()

    def entrar(self, email, base="http://testserver"):
        c = TestClient(main.app, base_url=base)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def activar(self, c, n):
        r = c.post("/api/push/suscribir", json=suscripcion(n))
        self.assertEqual(r.status_code, 200, r.text)

    @staticmethod
    def suscripciones():
        with SessionLocal() as db:
            return {(s.usuario_id, s.portal, s.endpoint.rsplit("-", 1)[1]) for s in db.query(SuscripcionPush)}

    def destinos(self):
        """Navegadores a los que se mandó cada aviso (por su número) y los datos del aviso."""
        return [({e.rsplit("-", 1)[1] for _, e, _, _ in d}, datos) for d, datos in self.enviados]

    # ------------------------------------------------------------ service worker, manifiesto y páginas
    def test_service_worker_y_manifiesto_en_los_dos_portales(self):
        for base, nombre in (("http://testserver", "Pawibook"), (NEGOCIOS, "Pawibook Negocios")):
            c = TestClient(main.app, base_url=base)
            self.addCleanup(c.close)
            sw = c.get("/sw.js")
            self.assertEqual(sw.status_code, 200, base)
            self.assertIn("javascript", sw.headers["content-type"])
            self.assertEqual(sw.headers["service-worker-allowed"], "/")
            self.assertIn("showNotification", sw.text)
            man = c.get("/manifest.webmanifest")
            self.assertEqual(man.status_code, 200, base)
            self.assertEqual(man.json()["name"], nombre)
            self.assertEqual(man.json()["start_url"], "/")
            self.assertIn('rel="manifest"', c.get("/trivia" if base != NEGOCIOS else "/").text)

    def test_la_tarjeta_sale_solo_con_sesion_y_claves(self):
        ana = self.entrar("ana@gmail.com")
        pagina = ana.get("/notificaciones").text
        self.assertIn("data-push-caja", pagina)
        self.assertIn('<meta name="pawibook-push" content="BPublicaDePrueba">', pagina)
        self.assertIn("data-sesion", pagina)
        anonimo = TestClient(main.app)
        self.addCleanup(anonimo.close)
        self.assertNotIn("pawibook-push", anonimo.get("/trivia").text, "sin sesión no se ofrece")
        with patch.dict(os.environ, {"PAWIBOOK_VAPID_PUBLICA": "", "PAWIBOOK_VAPID_PRIVADA": ""}):
            self.assertNotIn("data-push-caja", ana.get("/notificaciones").text, "sin claves VAPID no sale")
        dani = self.entrar("dani@gmail.com", NEGOCIOS)
        self.assertIn("data-push-caja", dani.get("/", follow_redirects=True).text, "panel de Negocios")

    def test_la_ventana_para_preguntar_sale_en_los_dos_portales(self):
        import re
        ana = self.entrar("ana@gmail.com")
        pagina = ana.get("/").text
        self.assertIn('id="pregunta-push"', pagina)
        self.assertIn("vacuna de tu calendario", pagina)
        self.assertIn("No volver a mostrar", pagina)
        primera = re.search(r'data-sesion="(\d+)\.([0-9a-f]{8})"', pagina)
        self.assertEqual(primera.group(1), "1", "la elección se guarda por cuenta (y por equipo, en el navegador)")
        otra = re.search(r'data-sesion="1\.([0-9a-f]{8})"', self.entrar("ana@gmail.com").get("/").text)
        self.assertNotEqual(primera.group(2), otra.group(1), "cada inicio de sesión tiene su marca («Ahora no»)")
        dani = self.entrar("dani@gmail.com", NEGOCIOS).get("/", follow_redirects=True).text
        self.assertIn('id="pregunta-push"', dani)
        self.assertIn("citas nuevas", dani, "texto de Negocios")
        anonimo = TestClient(main.app)
        self.addCleanup(anonimo.close)
        self.assertNotIn("pregunta-push", anonimo.get("/trivia").text)
        with patch.dict(os.environ, {"PAWIBOOK_VAPID_PUBLICA": ""}):
            self.assertNotIn('id="pregunta-push"', ana.get("/").text, "sin claves no se pregunta")

    # ------------------------------------------------------------ activar y desactivar
    def test_activar_pide_sesion_y_una_suscripcion_valida(self):
        anonimo = TestClient(main.app)
        self.addCleanup(anonimo.close)
        self.assertEqual(anonimo.post("/api/push/suscribir", json=suscripcion(1)).status_code, 401)
        ana = self.entrar("ana@gmail.com")
        self.assertEqual(ana.post("/api/push/suscribir", json={"endpoint": "x"}).status_code, 400)
        self.assertEqual(ana.post("/api/push/suscribir",
                                  json=suscripcion(1, "http://servicio-inseguro.com/1")).status_code, 400)
        with patch.dict(os.environ, {"PAWIBOOK_VAPID_PRIVADA": ""}):
            self.assertEqual(ana.post("/api/push/suscribir", json=suscripcion(1)).status_code, 404)
        self.activar(ana, 1)
        self.activar(ana, 1)  # el mismo navegador otra vez: no se duplica
        self.assertEqual(self.suscripciones(), {(1, "personas", "1")})
        # Si otra cuenta entra en el mismo navegador y lo activa, la suscripción pasa a ser suya
        self.activar(self.entrar("beto@gmail.com"), 1)
        self.assertEqual(self.suscripciones(), {(2, "personas", "1")})
        # Desactivar solo borra la propia
        self.activar(ana, 2)
        self.assertEqual(ana.post("/api/push/desuscribir", json={"endpoint": suscripcion(1)["endpoint"]}).json(),
                         {"ok": True})
        self.assertEqual(self.suscripciones(), {(2, "personas", "1"), (1, "personas", "2")})
        ana.post("/api/push/desuscribir", json={"endpoint": suscripcion(2)["endpoint"]})
        self.assertEqual(self.suscripciones(), {(2, "personas", "1")})

    def test_el_navegador_avisa_por_que_no_pudo_y_se_anota_una_vez(self):
        anotados = []
        with patch.object(push.seguridad, "registrar", side_effect=lambda ev, *a, **k: anotados.append((ev, k))):
            anonimo = TestClient(main.app)
            self.addCleanup(anonimo.close)
            self.assertEqual(anonimo.post("/api/push/error", json={"etapa": "permiso"}).status_code, 401)
            ana = TestClient(main.app, headers={"user-agent": "Mozilla/5.0 (Linux; Android 14; SM-A546E) "
                                                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"})
            self.addCleanup(ana.close)
            ana.post("/login", data={"email": "ana@gmail.com", "password": CLAVE})
            r = ana.post("/api/push/error", json={"etapa": "suscribir", "error": "AbortError",
                                                  "mensaje": "Registration failed\nfalso=1 <script>"})
            self.assertEqual(r.json(), {"ok": True})
            self.assertEqual(ana.post("/api/push/error", content=b"no es json",
                                      headers={"content-type": "application/json"}).status_code, 200)
            for _ in range(3):  # cada página vuelve a mandar la suscripción activa
                self.activar(ana, 1)
        fallos = [k for ev, k in anotados if ev == "push_fallo"]
        self.assertEqual(fallos[0]["etapa"], "suscribir")
        self.assertEqual(fallos[0]["error"], "AbortError")
        self.assertEqual(fallos[0]["mensaje"], "Registration failedfalso1 script", "una sola línea, sin símbolos")
        self.assertEqual(fallos[0]["equipo"], "movil/Android/Chrome")
        self.assertEqual(len([ev for ev, _ in anotados if ev == "push_activado"]), 1)

    def test_cada_portal_tiene_su_suscripcion_y_hay_un_maximo(self):
        self.activar(self.entrar("dani@gmail.com", NEGOCIOS), 1)
        self.activar(self.entrar("dani@gmail.com"), 2)
        self.assertEqual(self.suscripciones(), {(4, "negocios", "1"), (4, "personas", "2")})
        ana = self.entrar("ana@gmail.com")
        for n in range(10, 10 + push.MAX_POR_CUENTA + 2):
            self.activar(ana, n)
        mias = sorted(int(n) for u, _, n in self.suscripciones() if u == 1)
        self.assertEqual(len(mias), push.MAX_POR_CUENTA, "se quedan los navegadores más recientes")
        self.assertEqual(mias[-1], 10 + push.MAX_POR_CUENTA + 1)

    def test_cerrar_sesion_borra_la_suscripcion_de_ese_navegador(self):
        ana, beto = self.entrar("ana@gmail.com"), self.entrar("beto@gmail.com")
        self.activar(ana, 1)
        self.activar(beto, 2)
        self.assertEqual(ana.post("/logout", follow_redirects=False).status_code, 303)
        self.assertEqual(self.suscripciones(), {(2, "personas", "2")}, "otra persona puede usar ese navegador")

    # ------------------------------------------------------------ a quién le llega
    def test_el_aviso_llega_a_todos_los_duenos_menos_a_quien_actuo(self):
        ana, beto, carla = (self.entrar(f"{x}@gmail.com") for x in ("ana", "beto", "carla"))
        self.activar(ana, 1)
        self.activar(beto, 2)
        self.activar(carla, 3)
        self.assertEqual(carla.post("/api/publicacion/1/like").status_code, 200)  # Rocky (Carla) → Luna
        [(navegadores, datos)] = self.destinos()
        self.assertEqual(navegadores, {"1", "2"}, "Ana administra a Luna y Beto también es su dueño")
        self.assertEqual(datos["titulo"], "Luna")
        self.assertIn("Rocky", datos["cuerpo"])
        self.assertEqual(datos["url"], main.url_publica() + "/p/luna#post-1")
        # Toby (de Ana) da me gusta a Luna: Ana lo hizo, así que solo le llega a Beto
        self.enviados.clear()
        self.assertEqual(ana.post("/api/publicacion/1/like").status_code, 200)
        self.assertEqual([n for n, _ in self.destinos()], [{"2"}])
        # Sin suscripciones (o sin claves) no se manda nada
        self.enviados.clear()
        with patch.dict(os.environ, {"PAWIBOOK_VAPID_PRIVADA": ""}):
            beto.post("/api/publicacion/1/like")
        self.assertEqual(self.enviados, [])

    def test_los_avisos_de_un_negocio_van_al_portal_de_negocios(self):
        self.activar(self.entrar("dani@gmail.com", NEGOCIOS), 1)
        self.activar(self.entrar("dani@gmail.com"), 2)
        carla = self.entrar("carla@gmail.com")
        self.assertEqual(carla.post("/api/publicacion/2/like").status_code, 200)
        [(navegadores, datos)] = self.destinos()
        self.assertEqual(navegadores, {"1"}, "solo el navegador donde activó Pawibook Negocios")
        self.assertEqual(datos["titulo"], "Vete Sur · Negocios")
        self.assertEqual(datos["url"], main.url_publica() + "/p/vete#post-2", "su perfil público")
        self.assertEqual(push._url("/business/citas"), main.url_publica_negocios() + "/citas")
        with patch.dict(os.environ, {"PAWIBOOK_URL_NEGOCIOS": "https://business.pawibook.com"}):
            self.assertEqual(push._url("/business/citas"), "https://business.pawibook.com/citas")
            self.assertEqual(push._url("/business"), "https://business.pawibook.com/")

    def test_el_chat_de_la_familia_avisa_a_los_demas_duenos(self):
        ana, beto = self.entrar("ana@gmail.com"), self.entrar("beto@gmail.com")
        self.activar(ana, 1)
        self.activar(beto, 2)
        r = beto.post("/p/luna/familia/mensaje", data={"texto": "Ya le di su pastilla"},
                      headers={"accept": "application/json"})
        self.assertEqual(r.json()["ok"], True)
        [(navegadores, datos)] = self.destinos()
        self.assertEqual(navegadores, {"1"}, "quien escribió no recibe su propio mensaje")
        self.assertEqual(datos["titulo"], "Luna · familia")
        self.assertEqual(datos["cuerpo"], "Beto: Ya le di su pastilla")
        self.assertEqual(datos["etiqueta"], "familia-1")
        self.assertTrue(datos["url"].endswith("/p/luna/familia#chat"))

    # ------------------------------------------------------------ envío real (pywebpush simulado)
    def test_las_suscripciones_vencidas_se_borran(self):
        from pywebpush import WebPushException
        with SessionLocal() as db:
            for n in (1, 2, 3):
                s = suscripcion(n)
                db.add(SuscripcionPush(id=n, usuario_id=1, endpoint=s["endpoint"], p256dh="x", auth="y"))
            db.commit()
        respuestas = {"1": 410, "2": 500}
        enviados = []

        def webpush(info, datos, **kw):
            enviados.append((info["endpoint"], kw["vapid_claims"]["sub"], kw["ttl"]))
            codigo = respuestas.get(info["endpoint"].rsplit("-", 1)[1])
            if codigo:
                raise WebPushException("falló", response=SimpleNamespace(status_code=codigo))

        destinos = [(n, suscripcion(n)["endpoint"], "x", "y") for n in (1, 2, 3)]
        self._parches[2].stop()  # el _entregar de verdad
        try:
            with patch("pywebpush.webpush", webpush):
                push._entregar(destinos, {"titulo": "Luna", "cuerpo": "Hola", "url": "/"})
        finally:
            self._parches[2].start()
        self.assertEqual(len(enviados), 3, "un navegador que falla no frena a los demás")
        self.assertTrue(all(sub == "mailto:notificaciones@pawibook.com" for _, sub, _ in enviados))
        self.assertEqual(self.suscripciones(), {(1, "personas", "2"), (1, "personas", "3")},
                         "410 = ya no existe; un error del servicio (500) no la borra")

    # ------------------------------------------------------------ recordatorios sin abrir Pawibook
    def test_recordatorios_en_segundo_plano(self):
        manana = date.today() + timedelta(days=1)
        with SessionLocal() as db:
            db.add_all([Evento(id=1, perfil_id=1, tipo="vacuna", titulo="Vacuna triple", fecha=manana, alerta_dias=1),
                        Evento(id=2, perfil_id=2, tipo="vacuna", titulo="Vacuna", fecha=manana, alerta_dias=1)])
            db.commit()
        self.activar(self.entrar("beto@gmail.com"), 1)  # Beto (otro dueño de Luna) activó los avisos
        push.revisar_recordatorios()
        push.revisar_recordatorios()  # la segunda vuelta no repite
        with SessionLocal() as db:
            textos = [(n.perfil_id, n.texto) for n in db.query(Notificacion)]
        self.assertEqual(len(textos), 1, "Carla (Rocky) no activó los avisos: lo verá al entrar")
        self.assertEqual(textos[0][0], 1)
        self.assertIn("Vacuna triple de Luna es mañana", textos[0][1])
        [(navegadores, datos)] = self.destinos()
        self.assertEqual(navegadores, {"1"})
        self.assertTrue(datos["url"].endswith(f"/calendario?mes={manana:%Y-%m}"))
        # Al navegar, Ana no recibe otra notificación del mismo recordatorio
        self.entrar("ana@gmail.com").get("/calendario")
        with SessionLocal() as db:
            self.assertEqual(db.query(Notificacion).filter(Notificacion.perfil_id == 1).count(), 1)


if __name__ == "__main__":
    unittest.main()
