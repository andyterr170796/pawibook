"""«Cámara» al publicar una foto: cada formulario que sube una foto ofrece la cámara junto a la galería.

- El botón ([data-camara]) va dentro del mismo [data-fotos] que su <input type=file>: el JS deja ahí la foto tomada
  (en el celular con capture; en la computadora con la cámara web), así el envío es el de siempre.
- Sale oculto (hidden): el JS lo muestra solo si el equipo tiene cámara.
- La cabecera Permissions-Policy deja usar la cámara solo a Pawibook (camera=(self)), y el micrófono a nadie.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import Base, Perfil, SessionLocal, Usuario, engine  # noqa: E402

CLAVE = "ClaveSegura1"


def bloques_fotos(html: str) -> list:
    """Cada [data-fotos] con lo que hay hasta que se cierra (aprox.: hasta el siguiente </label> o el botón)."""
    return [html[m.start():m.start() + 1500] for m in re.finditer(r"data-fotos", html)]


class PruebasCamara(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        clave = utilidades.hash_password(CLAVE)
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana", email="ana@gmail.com", password_hash=clave, perfil_activo_id=1),
                Usuario(id=2, nombre="Carla", email="carla@gmail.com", password_hash=clave),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="perro"),
                Perfil(id=2, usuario_id=2, tipo="entidad", handle="vet-carla", nombre="Vet Carla",
                       categoria="veterinaria"),
            ])
            db.commit()
        ajustar_secuencias()
        self._parches = [patch.object(seguridad, "time", SimpleNamespace(time=lambda: 1_700_000_010.0))]
        for p in self._parches:
            p.start()

    def tearDown(self):
        for p in self._parches:
            p.stop()
        engine.dispose()

    def entrar(self, email):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        r = c.post("/login", data={"email": email, "password": CLAVE}, follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:300])
        return c

    def revisar(self, html, cuantos, nombre_campo="imagen"):
        bloques = bloques_fotos(html)
        self.assertEqual(len(bloques), cuantos, "un [data-fotos] por cada foto que se sube")
        for b in bloques:
            camara = b.index("data-camara")
            campo = re.search(rf'<input[^>]*type="file"[^>]*name="{nombre_campo}"|<input[^>]*name="{nombre_campo}"'
                              rf'[^>]*type="file"', b)
            self.assertIsNotNone(campo, "el campo de la foto está en el mismo bloque que «Cámara»")
            self.assertIn("hidden", b[camara:b.index(">", camara)], "oculto hasta saber si hay cámara")

    def test_familias(self):
        ana = self.entrar("ana@gmail.com")
        inicio = ana.get("/").text
        self.revisar(inicio, 2)  # compositor + ventana de la historia
        self.assertIn("Tomar la foto ahora", inicio)
        self.assertIn('class="txt">Galería</span>', inicio)
        self.revisar(ana.get("/p/luna").text, 1)
        self.revisar(ana.get("/hashtag/paseo").text, 1)
        self.revisar(ana.get("/perdidos/nuevo?tipo=encontrado").text, 1, "foto")

    def test_negocios(self):
        carla = self.entrar("carla@gmail.com")
        html = carla.get("/business/publicaciones").text
        self.revisar(html, 2)  # publicación + historia
        self.assertIn('class="txt">Elegir foto</span>', html)

    def test_la_camara_solo_para_pawibook(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        politica = c.get("/login").headers["permissions-policy"]
        self.assertIn("camera=(self)", politica)
        self.assertIn("microphone=()", politica)


if __name__ == "__main__":
    unittest.main()
