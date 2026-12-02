"""Pruebas del perfil: resumen de fotos (como en Facebook), página «Ver todas» y el menú «Más».

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Perfil, Publicacion, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"


class PruebasPerfilFotos(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Torres", email="ana@gmail.com", perfil_activo_id=1,
                        password_hash=utilidades.hash_password(CLAVE)),
                Usuario(id=2, nombre="Beto Ruiz", email="beto@gmail.com", perfil_activo_id=3,
                        password_hash=utilidades.hash_password(CLAVE)),
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="zuka", nombre="Zuka", especie="gato"),
                Perfil(id=2, usuario_id=1, tipo="mascota", handle="nieve", nombre="Nieve", especie="gato",
                       en_memoria=True),
                Perfil(id=3, usuario_id=2, tipo="mascota", handle="toby", nombre="Toby", especie="perro"),
            ])
            for i in range(1, 13):  # 12 fotos de Zuka y una publicación sin foto
                db.add(Publicacion(id=i, perfil_id=1, texto=f"Foto {i}", imagen=f"/uploads/posts/zuka-{i}.webp"))
            db.add(Publicacion(id=13, perfil_id=1, texto="Solo texto"))
            db.add(Publicacion(id=14, perfil_id=2, texto="Recuerdo", imagen="/uploads/posts/nieve.webp"))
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
        self.assertEqual(c.post("/login", data={"email": email, "password": CLAVE},
                                follow_redirects=False).status_code, 303)
        return c

    def test_resumen_de_fotos_en_el_perfil(self):
        r = TestClient(main.app).get("/p/zuka").text  # público, como el perfil
        self.assertIn("(12)", r)
        self.assertEqual(r.count('class="foto-mini"'), 9, "el resumen muestra las 9 más recientes")
        self.assertIn('data-foto="/uploads/posts/zuka-12.webp"', r)
        self.assertNotIn('data-foto="/uploads/posts/zuka-3.webp"', r)
        self.assertLess(r.index("zuka-12.webp"), r.index("zuka-11.webp"), "de la más nueva a la más antigua")
        self.assertIn('href="/p/zuka/fotos"', r, "hay más de 9: «Ver todas»")
        self.assertIn('data-enlace="/p/zuka?antes=13#post-12"', r, "cada foto lleva a su publicación")
        self.assertIn('id="visor-fotos"', r)
        sin_fotos = TestClient(main.app).get("/p/toby").text
        self.assertNotIn('class="foto-mini"', sin_fotos)
        self.assertNotIn('id="visor-fotos"', sin_fotos)

    def test_ver_todas(self):
        c = TestClient(main.app)
        r = c.get("/p/zuka/fotos")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text.count('class="foto-mini"'), 12)
        self.assertIn("12 fotos", r.text)
        with patch.object(main, "FOTOS_POR_PAGINA", 5):
            r = c.get("/p/zuka/fotos").text
            self.assertEqual(r.count('class="foto-mini"'), 5)
            self.assertIn('href="/p/zuka/fotos?antes=8"', r, "página siguiente")
            self.assertEqual(c.get("/p/zuka/fotos?antes=8").text.count('class="foto-mini"'), 5)
        self.assertEqual(c.get("/p/nadie/fotos").status_code, 404)

    def test_mascota_en_memoria_solo_la_ve_su_familia(self):
        self.assertEqual(self.entrar("beto@gmail.com").get("/p/nieve/fotos").status_code, 404)
        self.assertEqual(TestClient(main.app).get("/p/nieve/fotos").status_code, 404)
        self.assertEqual(self.entrar("ana@gmail.com").get("/p/nieve/fotos").status_code, 200)

    def test_menu_mas_solo_para_la_familia(self):
        mio = self.entrar("ana@gmail.com").get("/p/zuka").text
        menu = mio[mio.index('<details class="menu-mas">'):mio.index("</details>")]
        self.assertIn("Reportar pérdida", menu)
        self.assertIn("/perfil/1/memoria", menu)
        self.assertIn("Editar perfil", mio[:mio.index('<details class="menu-mas">')], "editar sigue a la vista")
        ajeno = self.entrar("beto@gmail.com").get("/p/zuka").text
        self.assertNotIn("menu-mas", ajeno)
        self.assertNotIn("/perfil/1/memoria", ajeno)

    # ------------------------------------------------------------ cambio rápido de foto y portada desde el perfil
    def png(self, color=(1, 58, 111), tam=(400, 300)):
        import io as _io
        from PIL import Image
        b = _io.BytesIO()
        Image.new("RGB", tam, color).save(b, "PNG")
        return b.getvalue()

    def test_cambio_rapido_solo_para_su_familia(self):
        mio = self.entrar("ana@gmail.com").get("/p/zuka").text
        self.assertIn('action="/perfil/1/imagen"', mio)
        self.assertIn("cropperjs/1.6.2/cropper.min.js", mio, "encuadre antes de subir")
        self.assertIn('id="dialogo-recorte"', mio)
        ajeno = self.entrar("beto@gmail.com").get("/p/zuka").text
        self.assertNotIn("/perfil/1/imagen", ajeno)
        self.assertNotIn("cropper.min.js", ajeno)

    def test_cambiar_foto_y_portada(self):
        ana = self.entrar("ana@gmail.com")
        for campo in ("foto", "portada"):
            r = ana.post("/perfil/1/imagen", data={"campo": campo},
                         files={"imagen": ("x.png", self.png(), "image/png")}, follow_redirects=False)
            self.assertEqual((r.status_code, r.headers["location"]), (303, "/p/zuka"))
        with SessionLocal() as db:
            zuka = db.get(Perfil, 1)
            foto, portada = zuka.foto, zuka.portada
        self.assertTrue(foto.startswith("/uploads/perfiles/") and portada.startswith("/uploads/portadas/"))
        archivo = os.path.join(utilidades.UPLOADS_DIR, foto[len("/uploads/"):])
        self.assertTrue(os.path.exists(archivo))
        ana.post("/perfil/1/imagen", data={"campo": "foto"}, files={"imagen": ("y.png", self.png((200, 0, 0)), "image/png")})
        self.assertFalse(os.path.exists(archivo), "la foto anterior se borra")

    def test_cambio_rapido_rechaza_lo_que_no_corresponde(self):
        beto = self.entrar("beto@gmail.com")
        r = beto.post("/perfil/1/imagen", data={"campo": "foto"}, files={"imagen": ("x.png", self.png(), "image/png")})
        self.assertEqual(r.status_code, 404, "una mascota ajena")
        ana = self.entrar("ana@gmail.com")
        r = ana.post("/perfil/1/imagen", data={"campo": "nombre"}, files={"imagen": ("x.png", self.png(), "image/png")})
        self.assertEqual(r.status_code, 400)
        ana.post("/perfil/1/imagen", data={"campo": "foto"}, files={"imagen": ("x.png", b"no soy una imagen", "image/png")})
        with SessionLocal() as db:
            self.assertIsNone(db.get(Perfil, 1).foto)


if __name__ == "__main__":
    unittest.main()
