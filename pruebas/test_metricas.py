"""Pruebas del panel de métricas (/superadmin): solo la cuenta de PAWIBOOK_SUPERADMIN entra (nadie más, ni los
administradores) y las visitas se cuentan por ruta y dispositivo, sin bots, archivos ni la API. Los errores guardan
qué página o qué dirección falló (agrupada, sin datos de nadie) y los programas que buscan fallas cuentan como bots.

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
import metricas  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Perfil, SessionLocal, Usuario, VisitaDiaria, VisitanteDiario, engine  # noqa: E402

CLAVE = "ClaveSegura1"
HASH = utilidades.hash_password(CLAVE)
DUENO = "dueno@gmail.com"
CELULAR = ("Mozilla/5.0 (Linux; Android 14; SM-A546E) AppleWebKit/537.36 (KHTML, like Gecko) "
           "Chrome/131.0 Mobile Safari/537.36")
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/18.1 Mobile/15E148 Safari/604.1")
PC = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
IPAD = "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari"
BOT = "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"
IDIOMA = "es-PE,es;q=0.9"  # todo navegador real lo manda


def navegador(ua, idioma=IDIOMA):
    cabeceras = {"user-agent": ua}
    if idioma:
        cabeceras["accept-language"] = idioma
    return TestClient(main.app, headers=cabeceras)


class PruebasMetricas(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        metricas.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Dueño", email=DUENO, password_hash=HASH, perfil_activo_id=1),
                Usuario(id=2, nombre="Admin", email="admin@gmail.com", password_hash=HASH, es_admin=True),
                Usuario(id=3, nombre="Carla", email="carla@gmail.com", password_hash=HASH),
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="rocky", nombre="Rocky", especie="perro"),
                Perfil(id=2, usuario_id=3, tipo="entidad", handle="vete", nombre="Vete", categoria="veterinaria"),
            ])
            db.commit()
        ajustar_secuencias()
        self._parches = [patch.dict(os.environ, {"PAWIBOOK_SUPERADMIN": DUENO.upper()}),
                         patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))]
        for p in self._parches:
            p.start()

    def tearDown(self):
        for p in self._parches:
            p.stop()
        metricas.reiniciar()
        engine.dispose()

    def entrar(self, email, ua=PC):
        c = navegador(ua)
        self.addCleanup(c.close)
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def test_solo_el_superadmin_entra(self):
        dueno = self.entrar(DUENO)
        r = dueno.get("/superadmin")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Métricas de Pawibook", r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertIn('href="/superadmin"', dueno.get("/").text, "solo él ve el enlace en el menú")
        for email in ("admin@gmail.com", "carla@gmail.com"):
            c = self.entrar(email)
            self.assertEqual(c.get("/superadmin").status_code, 404, email)
            self.assertNotIn('href="/superadmin"', c.get("/buscar").text)
        self.assertEqual(TestClient(main.app).get("/superadmin", follow_redirects=False).status_code, 404)
        with patch.dict(os.environ, {"PAWIBOOK_SUPERADMIN": ""}):
            self.assertEqual(dueno.get("/superadmin").status_code, 404, "sin la variable no entra nadie")
        with patch.dict(os.environ, {"PAWIBOOK_SUPERADMIN": f"otra@gmail.com, {DUENO} ,carla@gmail.com"}):
            self.assertEqual(dueno.get("/superadmin").status_code, 200, "varias cuentas, separadas por comas")
            self.assertEqual(self.entrar("carla@gmail.com").get("/superadmin").status_code, 200)
            self.assertEqual(self.entrar("admin@gmail.com").get("/superadmin").status_code, 404)
        with SessionLocal() as db:  # una cuenta sin el correo confirmado no tiene sesión
            db.query(Usuario).filter(Usuario.id == 1).update({"correo_verificado": False})
            db.commit()
        self.assertEqual(dueno.get("/superadmin", follow_redirects=False).status_code, 404)

    def test_panel_pawi_agrupa_por_dispositivo_y_respeta_el_periodo(self):
        hoy = date.today()
        metricas.registrar_consulta_pawi(hoy, "pc", [100_000, 300_000])
        metricas.registrar_consulta_pawi(hoy, "movil", [100_000, None])
        metricas.registrar_consulta_pawi(hoy - timedelta(days=8), "tablet", [800_000])
        dueno = self.entrar(DUENO)
        for dias, costo in ((7, "0,000500"), (30, "0,001300")):
            r = dueno.get(f"/superadmin?dias={dias}")
            self.assertEqual(r.status_code, 200)
            self.assertIn("Consultas por día", r.text)
            self.assertIn(f"US$ {costo} en el período", r.text)
            self.assertIn("Ver detalle diario por dispositivo", r.text)
            self.assertIn("cuyo costo no se pudo estimar", r.text)

    def test_cuenta_visitas_por_ruta_y_dispositivo(self):
        celular, iphone, pc, bot = (navegador(ua) for ua in (CELULAR, IPHONE, PC, BOT))
        for c in (celular, iphone, pc, bot):
            self.addCleanup(c.close)
        celular.get("/p/rocky")
        celular.get("/p/vete")
        celular.get("/trivia")
        iphone.get("/p/rocky")
        pc.get("/p/rocky")
        bot.get("/p/rocky")
        celular.get("/static/css/pawibook.css")  # archivos: no cuentan
        celular.get("/salud")
        celular.get("/no-existe")
        celular.get("/login?next=/x")
        celular.get("/business/")  # rutas de los routers incluidos (Negocios, citas...)
        metricas.guardar()
        with SessionLocal() as db:
            filas = {(v.ruta, v.dispositivo): v.vistas for v in db.query(VisitaDiaria)}
            visitantes = db.query(VisitanteDiario).all()
        self.assertEqual(filas[("/p/{handle}", "movil")], 3, "los perfiles se suman en una sola ruta")
        self.assertEqual(filas[("/p/{handle}", "pc")], 1)
        self.assertEqual(filas[("/p/{handle}", "bot")], 1)
        self.assertEqual(filas[("(error 404) /no-existe", "movil")], 1, "con la dirección que falló")
        self.assertEqual(filas[("/business/", "movil")], 1)
        self.assertNotIn("/static/css/pawibook.css", {r for r, _ in filas})
        self.assertNotIn("/salud", {r for r, _ in filas})
        self.assertEqual(len(visitantes), 3, "un visitante por equipo y día; los bots no cuentan")
        self.assertEqual(sorted((v.sistema, v.navegador) for v in visitantes),
                         [("Android", "Chrome"), ("Windows", "Chrome"), ("iOS", "Safari")])
        self.assertTrue(all(len(v.huella) == 16 and "testclient" not in v.huella for v in visitantes))
        # Guardar de nuevo suma (no duplica filas ni visitantes)
        celular.get("/p/rocky")
        metricas.guardar()
        with SessionLocal() as db:
            self.assertEqual(db.query(VisitaDiaria).filter(VisitaDiaria.ruta == "/p/{handle}",
                                                           VisitaDiaria.dispositivo == "movil").one().vistas, 4)
            self.assertEqual(db.query(VisitanteDiario).count(), 3)
        panel = self.entrar(DUENO).get("/superadmin?dias=7").text
        self.assertIn("Perfil", panel)
        self.assertIn("Celular", panel)
        self.assertIn("Android", panel)

    def test_errores_por_pagina_y_programas_que_buscan_fallas(self):
        celular, sin_idioma = navegador(CELULAR), navegador(PC, idioma=None)
        for c in (celular, sin_idioma):
            self.addCleanup(c.close)
        self.assertEqual(celular.get("/p/no-existe").status_code, 404)    # perfil borrado: página de Pawibook
        celular.get("/promo/2024/rocky-perez")                              # dirección que no existe: primer tramo
        celular.get("/Luna%20P%C3%A9rez")                                   # sin espacios, tildes ni números
        celular.get("/business/no-existe/7")                                # Negocios en un solo dominio
        for sondeo in ("/wp-login.php", "/.env", "/phpmyadmin/", "/wp-admin/setup-config.php", "/backup.sql.gz",
                       "/cgi-bin/luci", "/vendor/phpunit/phpunit/src/Util/PHP/eval-stdin.php", "/.git/config"):
            self.assertEqual(celular.get(sondeo).status_code, 404, sondeo)
        sin_idioma.get("/p/rocky")       # dice ser Chrome pero no manda Accept-Language: no es un navegador
        sin_idioma.get("/otra-cosa")
        self.assertEqual(celular.get("/apple-touch-icon.png").headers["content-type"], "image/png")
        self.assertEqual(celular.get("/apple-touch-icon-precomposed.png").status_code, 200)
        self.assertEqual(celular.get("/favicon.ico").status_code, 200)
        metricas.guardar()
        with SessionLocal() as db:
            filas = {(v.ruta, v.dispositivo): v.vistas for v in db.query(VisitaDiaria)}
            visitantes = db.query(VisitanteDiario).count()
        self.assertEqual(filas, {
            ("(error 404) /p/{handle}", "movil"): 1,
            ("(error 404) /promo/…", "movil"): 1,
            ("(error 404) /LunaPrez", "movil"): 1,
            ("(error 404) /business/no-existe/…", "movil"): 1,
            ("(sondeo)", "bot"): 8,
            ("/p/{handle}", "bot"): 1,
            ("(error 404) /otra-cosa", "bot"): 1,
        }, "los íconos no cuentan; los sondeos van juntos y como bots")
        self.assertEqual(visitantes, 1, "solo el celular; ni los sondeos ni los que no mandan idioma son visitantes")
        with SessionLocal() as db:  # los errores guardados antes de este cambio no tienen la dirección
            db.add(VisitaDiaria(fecha=date.today(), ruta="(error 404)", dispositivo="pc", sesion=False, vistas=5))
            db.commit()
        panel = self.entrar(DUENO).get("/superadmin?dias=7").text
        tabla = panel[panel.index('id="errores"'):]
        tabla = tabla[:tabla.index("</section>")]
        self.assertIn("<b>Perfil</b><small>/p/{handle}</small>", tabla)
        self.assertIn("<b>Dirección que no existe</b><small>/promo/…</small>", tabla)
        self.assertIn("Sin detalle", tabla)
        self.assertIn("9 en el período", tabla, "5 viejos + 4 de personas; sin sondeos ni bots")
        self.assertNotIn("wp-login", tabla)
        self.assertIn("de ellas 8 de programas que buscan fallas", panel)

    def test_tope_de_direcciones_distintas_por_dia(self):
        celular = navegador(CELULAR)
        self.addCleanup(celular.close)
        with patch.object(metricas, "MAX_TRAMOS_DIA", 2):
            for ruta in ("/uno", "/dos", "/tres", "/cuatro", "/uno/otra-vez"):
                celular.get(ruta)
        metricas.guardar()
        with SessionLocal() as db:
            filas = {v.ruta: v.vistas for v in db.query(VisitaDiaria)}
        self.assertEqual(filas, {"(error 404) /uno": 1, "(error 404) /dos": 1, "(error 404) /(otras)": 3},
                         "pasado el tope, las direcciones nuevas del día se juntan")

    def test_clasificacion_de_equipos(self):
        self.assertEqual([metricas.dispositivo_de(ua) for ua in (CELULAR, IPHONE, PC, IPAD, BOT, "")],
                         ["movil", "movil", "pc", "tablet", "bot", "bot"])
        self.assertEqual(metricas.navegador_de(CELULAR.replace("Chrome", "Chrome") + " FBAV/450"), "Facebook / Instagram")
        self.assertEqual(metricas.sistema_de(PC), "Windows")

    def test_las_huellas_viejas_se_borran(self):
        with SessionLocal() as db:
            viejo = date.today() - timedelta(days=metricas.RETENCION_DIAS + 1)
            db.add_all([VisitanteDiario(fecha=viejo, huella="a" * 16, dispositivo="pc", sistema="Windows", navegador="Chrome"),
                        VisitanteDiario(fecha=date.today(), huella="b" * 16, dispositivo="pc", sistema="Windows",
                                        navegador="Chrome")])
            db.commit()
        metricas.guardar()
        with SessionLocal() as db:
            self.assertEqual([v.huella for v in db.query(VisitanteDiario)], ["b" * 16])

    # ------------------------------------------------------------ Microsoft Clarity (con aviso de cookies)
    def test_clarity_solo_con_id_y_fuera_de_paginas_privadas(self):
        etiqueta = "www.clarity.ms/tag/"
        publico = TestClient(main.app)
        self.addCleanup(publico.close)
        self.assertNotIn(etiqueta, publico.get("/trivia").text, "sin PAWIBOOK_CLARITY_ID no se carga")
        with patch.dict(os.environ, {"PAWIBOOK_CLARITY_ID": "abc123xyz9"}):
            trivia = publico.get("/trivia").text
            self.assertIn(etiqueta, trivia)
            self.assertIn('"abc123xyz9"', trivia)
            self.assertIn('id="aviso-cookies"', trivia, "solo se carga si la persona acepta")
            self.assertIn("Cambiar mi elección", publico.get("/privacidad").text)
            self.assertIn(etiqueta, publico.get("/business/").text, "portada de Negocios sin sesión")
            self.assertNotIn(etiqueta, publico.get("/verificar/pendiente").text, "páginas con enlaces de correo")
            dueno = self.entrar(DUENO)
            self.assertIn(etiqueta, dueno.get("/p/rocky").text)
            for privada in ("/cuenta", "/superadmin", "/notificaciones", "/citas", "/business/perfil/nuevo"):
                self.assertNotIn(etiqueta, dueno.get(privada).text, privada)
        with patch.dict(os.environ, {"PAWIBOOK_CLARITY_ID": "x\"><script>"}):
            self.assertNotIn(etiqueta, publico.get("/trivia").text, "un ID raro no se usa")


if __name__ == "__main__":
    unittest.main()
