"""Pruebas de la verificación de negocios con su RUC.

- El RUC se valida (11 dígitos, prefijo de la SUNAT y dígito verificador) antes de guardarlo.
- El negocio lo envía desde su panel; queda "pendiente" y el admin lo ve primero, con el RUC y el enlace a la SUNAT.
- Solo un admin aprueba, rechaza (con motivo) o quita el ✓, y no se aprueba sin un RUC válido. El negocio recibe aviso.
- El RUC no aparece en el perfil público, el mapa ni Pawi (el RUC 10 lleva el DNI del dueño).
- Si un negocio verificado cambia de nombre o de RUC, pierde el ✓ hasta una nueva revisión.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Notificacion, Perfil, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"
HASH_CLAVE = utilidades.hash_password(CLAVE)
RUC = "20131312955"        # válido (dígito verificador correcto)
OTRO_RUC = "20100070970"   # válido
RUC_MALO = "20131312954"   # dígito verificador incorrecto


class PruebasVerificacion(unittest.TestCase):
    """Ana tiene la veterinaria Vet Ana; Beto es admin; Carla tiene otro negocio y una gata."""

    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Vet", email="ana@gmail.com", password_hash=HASH_CLAVE),
                Usuario(id=2, nombre="Beto Admin", email="beto@gmail.com", password_hash=HASH_CLAVE, es_admin=True),
                Usuario(id=3, nombre="Carla Tienda", email="carla@gmail.com", password_hash=HASH_CLAVE,
                        perfil_activo_id=3),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="entidad", handle="vet-ana", nombre="Vet Ana", categoria="veterinaria",
                       distrito="Surco", lat=-12.14, lng=-76.99),
                Perfil(id=2, usuario_id=3, tipo="entidad", handle="tienda-carla", nombre="Tienda Carla",
                       categoria="tienda"),
                Perfil(id=3, usuario_id=3, tipo="mascota", handle="mora", nombre="Mora", especie="gato",
                       distrito="Surco"),
            ])
            db.commit()
        ajustar_secuencias()
        self._parche = patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))
        self._parche.start()

    def tearDown(self):
        self._parche.stop()
        engine.dispose()

    def entrar(self, email):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        r = c.post("/login", data={"email": email, "password": CLAVE}, follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:300])
        return c

    def perfil(self, pid=1):
        with SessionLocal() as db:
            return db.get(Perfil, pid)

    def avisos(self, pid=1):
        with SessionLocal() as db:
            return [n.texto for n in db.query(Notificacion).filter(Notificacion.perfil_id == pid)]

    def solicitar(self, c, ruc=RUC):
        return c.post("/business/verificacion", data={"ruc": ruc}, follow_redirects=False)

    # ------------------------------------------------------------ RUC
    def test_validacion_del_ruc(self):
        self.assertEqual(utilidades.ruc_valido(RUC), RUC)
        self.assertEqual(utilidades.ruc_valido(" 20-131-312-955 "), RUC, "acepta espacios, puntos y guiones")
        for malo in (RUC_MALO, "2013131295", "201313129551", "30131312955", "abc", "", None):
            self.assertIsNone(utilidades.ruc_valido(malo), malo)

    def test_el_negocio_envia_su_ruc(self):
        c = self.entrar("ana@gmail.com")
        panel = c.get("/business/")
        self.assertIn("Verifica tu negocio", panel.text)
        self.assertIn('action="/business/verificacion"', panel.text)

        self.assertEqual(self.solicitar(c, RUC_MALO).status_code, 303)
        self.assertIsNone(self.perfil().ruc, "un RUC inválido no se guarda")

        self.assertEqual(self.solicitar(c, "20131312955").status_code, 303)
        pf = self.perfil()
        self.assertEqual((pf.ruc, pf.verificacion, pf.verificada), (RUC, "pendiente", False))
        self.assertIsNotNone(pf.verificacion_fecha)
        self.assertIn("En revisión", c.get("/business/").text)

    def test_hace_falta_sesion_y_negocio(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        r = self.solicitar(c)
        self.assertIn(r.status_code, (303, 401))
        self.assertIsNone(self.perfil().ruc)

    # ------------------------------------------------------------ admin
    def test_admin_ve_la_solicitud_y_aprueba(self):
        self.solicitar(self.entrar("ana@gmail.com"))
        admin = self.entrar("beto@gmail.com")
        pagina = admin.get("/admin").text
        self.assertIn(RUC, pagina)
        self.assertIn("e-consultaruc.sunat.gob.pe", pagina)
        self.assertIn("1 por revisar", pagina)
        self.assertLess(pagina.index("Vet Ana"), pagina.index("Tienda Carla"), "las pendientes van primero")

        r = admin.post("/admin/perfil/1/verificacion/aprobar", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        pf = self.perfil()
        self.assertEqual((pf.verificada, pf.verificacion), (True, None))
        self.assertTrue(any("verificado" in t for t in self.avisos()), "el negocio recibe aviso")

    def test_no_se_aprueba_sin_ruc(self):
        admin = self.entrar("beto@gmail.com")
        admin.post("/admin/perfil/2/verificacion/aprobar")
        self.assertFalse(self.perfil(2).verificada, "la verificación es con RUC")

    def test_rechazo_con_motivo_y_quitar(self):
        ana = self.entrar("ana@gmail.com")
        self.solicitar(ana)
        admin = self.entrar("beto@gmail.com")
        admin.post("/admin/perfil/1/verificacion/rechazar", data={"nota": "El RUC figura como BAJA DE OFICIO."})
        pf = self.perfil()
        self.assertEqual((pf.verificada, pf.verificacion), (False, "rechazada"))
        self.assertEqual(pf.verificacion_nota, "El RUC figura como BAJA DE OFICIO.")
        self.assertIn("BAJA DE OFICIO", ana.get("/business/").text, "el negocio ve el motivo")
        self.assertTrue(any("No pudimos verificar" in t for t in self.avisos()))

        self.solicitar(ana)  # vuelve a enviarlo
        self.assertEqual(self.perfil().verificacion, "pendiente")
        admin.post("/admin/perfil/1/verificacion/aprobar")
        admin.post("/admin/perfil/1/verificacion/quitar")
        self.assertEqual((self.perfil().verificada, self.perfil().verificacion), (False, None))

    def test_solo_el_admin_verifica(self):
        ana = self.entrar("ana@gmail.com")
        self.solicitar(ana)
        for accion in ("aprobar", "rechazar", "quitar"):
            self.assertEqual(ana.post(f"/admin/perfil/1/verificacion/{accion}").status_code, 404)
        self.assertFalse(self.perfil().verificada)
        admin = self.entrar("beto@gmail.com")
        self.assertEqual(admin.post("/admin/perfil/1/verificacion/otra").status_code, 404)

    # ------------------------------------------------------------ privacidad y cambios
    def test_el_ruc_no_se_muestra_a_las_familias(self):
        self.solicitar(self.entrar("ana@gmail.com"))
        self.entrar("beto@gmail.com").post("/admin/perfil/1/verificacion/aprobar")
        carla = self.entrar("carla@gmail.com")
        for ruta in ("/p/vet-ana", "/api/mapa", "/pet-friendly"):
            r = carla.get(ruta)
            self.assertEqual(r.status_code, 200, ruta)
            self.assertNotIn(RUC, r.text, ruta)
        pawi = main.asistente._buscar({"tipo": "entidad", "categoria": None, "texto": "Vet Ana", "distrito": None})
        self.assertIn("Vet Ana", str(pawi), "Pawi encuentra el negocio")
        self.assertNotIn(RUC, str(pawi), "pero no recibe su RUC")

    def test_cambiar_nombre_o_ruc_pide_otra_revision(self):
        ana = self.entrar("ana@gmail.com")
        self.solicitar(ana)
        self.entrar("beto@gmail.com").post("/admin/perfil/1/verificacion/aprobar")

        # el mismo RUC no cambia nada
        self.solicitar(ana)
        self.assertTrue(self.perfil().verificada)

        # editar sin cambiar el nombre conserva el ✓
        datos = {"nombre": "Vet Ana", "categoria": "veterinaria", "descripcion": "Atención 24 horas"}
        ana.post("/business/perfil/1/editar", data=datos)
        self.assertTrue(self.perfil().verificada)

        ana.post("/business/perfil/1/editar", data={**datos, "nombre": "Clínica Otra Marca"})
        pf = self.perfil()
        self.assertEqual((pf.verificada, pf.verificacion), (False, "pendiente"), "otro nombre: se revisa de nuevo")

        self.entrar("beto@gmail.com").post("/admin/perfil/1/verificacion/aprobar")
        self.solicitar(ana, OTRO_RUC)
        pf = self.perfil()
        self.assertEqual((pf.ruc, pf.verificada, pf.verificacion), (OTRO_RUC, False, "pendiente"))

    def test_un_negocio_no_toca_la_verificacion_de_otro(self):
        carla = self.entrar("carla@gmail.com")
        self.solicitar(carla)
        self.assertIsNone(self.perfil(1).ruc, "solo cambia el negocio activo de quien lo envía")
        self.assertEqual(self.perfil(2).ruc, RUC)


if __name__ == "__main__":
    unittest.main()
