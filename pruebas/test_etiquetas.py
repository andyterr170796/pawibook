"""Pruebas de etiquetar (@menciones) y de los hashtags (#tema).

- El texto se escapa siempre; #hashtags y @menciones no salen de correos, URLs ni palabras («C#», «ana@gmail.com»).
  Solo se enlazan las @ de perfiles que existen y no están en memoria.
- Etiquetar avisa una vez a cada perfil (en publicaciones y comentarios, en los dos portales), pero no a la misma
  familia del autor, a una mascota en memoria ni a quien ya recibe «comentó» o «respondió» por ese comentario.
- /hashtag/{tema} es pública, no distingue tildes ni mayúsculas y no muestra mascotas en memoria. Tendencias en el
  inicio; Buscar muestra los hashtags (y «#playa» sigue buscando perfiles).
- /api/menciones pide sesión y da primero los perfiles propios y los que sigue la cuenta.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA, ajustar_secuencias  # noqa: F401  (antes que la app)

from fastapi.testclient import TestClient  # noqa: E402

import etiquetas  # noqa: E402
import main  # noqa: E402
import seguridad  # noqa: E402
import utilidades  # noqa: E402
from models import (  # noqa: E402
    Base, Comentario, HashtagPublicacion, Notificacion, Perfil, Publicacion, SessionLocal, Seguimiento, Usuario,
    engine,
)
from utilidades import enlazar_texto, hashtags_de, menciones_de, normalizar_tag  # noqa: E402

CLAVE = "ClaveSegura1"
HASH_CLAVE = utilidades.hash_password(CLAVE)


class PruebasTexto(unittest.TestCase):
    def test_hashtags_y_menciones_del_texto(self):
        t = ("Hola @Luna-perez y @toby. #Vacunación #vacunacion #salud2026 #123 C# a#b ana@gmail.com "
             "https://x.com/a#b?c=@d @luna-")
        self.assertEqual(hashtags_de(t), ["vacunacion", "salud2026"])
        self.assertEqual(menciones_de(t), ["luna-perez", "toby", "luna"])
        self.assertEqual(normalizar_tag("Ñandú"), "nandu")
        self.assertEqual(normalizar_tag("123"), "", "un hashtag necesita alguna letra")

    def test_enlaza_solo_lo_que_existe_y_escapa(self):
        html = str(enlazar_texto("@toby y @nadie #Paseo <b>hola</b> https://x.com/?a=1&b=2\nfin", {"toby"}))
        self.assertIn('<a href="/p/toby" class="mencion">@toby</a>', html)
        self.assertIn("@nadie", html)
        self.assertNotIn('href="/p/nadie"', html)
        self.assertIn('<a href="/hashtag/paseo" class="hashtag">#Paseo</a>', html)
        self.assertIn("&lt;b&gt;hola&lt;/b&gt;", html)
        self.assertIn('href="https://x.com/?a=1&amp;b=2"', html)
        self.assertIn("<br>fin", html)
        malo = str(enlazar_texto('@a"onmouseover=alert(1) #x"><script>', {"a"}))
        self.assertNotIn("<script>", malo)
        self.assertNotIn('"onmouseover', malo)

    def test_en_negocios_los_enlaces_van_al_portal_de_familias(self):
        html = str(enlazar_texto("#vacunas @toby", {"toby"}, lambda ruta: "/ir/personas?a=" + ruta))
        self.assertIn('href="/ir/personas?a=/hashtag/vacunas"', html)
        self.assertIn('href="/ir/personas?a=/p/toby"', html)


class Escenario(unittest.TestCase):
    """Ana tiene a Luna (1) y a Mora (5); Beto a Toby (2, sigue a Luna); Carla la Vet Carla (3); Dani a Rex (4) y a
    Kiara (6, en memoria). La cuenta de Ana sigue a la Vet Carla."""

    def setUp(self):
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        seguridad.limitador.reiniciar()
        with SessionLocal() as db:
            db.add_all([
                Usuario(id=1, nombre="Ana Pérez", email="ana@gmail.com", password_hash=HASH_CLAVE, perfil_activo_id=1),
                Usuario(id=2, nombre="Beto", email="beto@gmail.com", password_hash=HASH_CLAVE, perfil_activo_id=2),
                Usuario(id=3, nombre="Carla", email="carla@gmail.com", password_hash=HASH_CLAVE),
                Usuario(id=4, nombre="Dani", email="dani@gmail.com", password_hash=HASH_CLAVE, perfil_activo_id=4),
            ])
            db.add_all([
                Perfil(id=1, usuario_id=1, tipo="mascota", handle="luna", nombre="Luna", especie="perro"),
                Perfil(id=2, usuario_id=2, tipo="mascota", handle="toby", nombre="Toby", especie="gato"),
                Perfil(id=3, usuario_id=3, tipo="entidad", handle="vet-carla", nombre="Vet Carla",
                       categoria="veterinaria"),
                Perfil(id=4, usuario_id=4, tipo="mascota", handle="rex", nombre="Rex", especie="perro"),
                Perfil(id=5, usuario_id=1, tipo="mascota", handle="mora", nombre="Mora", especie="gato"),
                Perfil(id=6, usuario_id=4, tipo="mascota", handle="kiara", nombre="Kiara", especie="perro",
                       en_memoria=True),
            ])
            db.add_all([Seguimiento(usuario_id=2, perfil_id=1), Seguimiento(usuario_id=1, perfil_id=3)])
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

    def entrar(self, email):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        r = c.post("/login", data={"email": email, "password": CLAVE}, follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:300])
        return c

    def avisos(self, perfil_id, tipo=None):
        with SessionLocal() as db:
            q = db.query(Notificacion).filter(Notificacion.perfil_id == perfil_id)
            if tipo:
                q = q.filter(Notificacion.tipo == tipo)
            return [n.texto for n in q]

    def tags(self):
        with SessionLocal() as db:
            return sorted((h.publicacion_id, h.etiqueta) for h in db.query(HashtagPublicacion))


class PruebasEtiquetar(Escenario):
    def test_publicar_etiquetando_avisa_una_vez_a_cada_uno(self):
        ana = self.entrar("ana@gmail.com")
        datos = {"texto": "Paseo con @toby, @Vet-Carla, @mora, @kiara y @nadie #Paseo #paseo #Playa",
                 "clave_envio": "pub-1"}
        self.assertEqual(ana.post("/publicar", data=datos, follow_redirects=False).status_code, 303)
        ana.post("/publicar", data=datos, follow_redirects=False)  # doble toque: no repite nada
        self.assertEqual(len(self.avisos(2, "mencion")), 1)
        self.assertIn("Luna etiquetó a Toby en una publicación", self.avisos(2, "mencion")[0])
        self.assertEqual(len(self.avisos(3, "mencion")), 1, "los negocios también se etiquetan")
        self.assertEqual(self.avisos(5), [], "Mora es de la misma familia: no se avisa")
        self.assertEqual(self.avisos(6), [], "Kiara está en memoria")
        with SessionLocal() as db:
            pid = db.query(Publicacion.id).one()[0]
            enlace = db.query(Notificacion.enlace).filter(Notificacion.perfil_id == 2).scalar()
        self.assertEqual(enlace, f"/p/luna#post-{pid}")
        self.assertEqual(self.tags(), [(pid, "paseo"), (pid, "playa")])
        html = ana.get("/p/luna").text
        self.assertIn('<a href="/p/toby" class="mencion">@toby</a>', html)
        self.assertIn('<a href="/p/vet-carla" class="mencion">@Vet-Carla</a>', html)
        self.assertNotIn('href="/p/kiara"', html, "a una mascota en memoria no se enlaza")
        self.assertNotIn('href="/p/nadie"', html)
        self.assertIn('href="/hashtag/paseo" class="hashtag"', html)

    def test_comentar_etiquetando(self):
        with SessionLocal() as db:
            db.add(Publicacion(id=1, perfil_id=1, texto="Primer día en la playa"))
            db.commit()
        ajustar_secuencias()
        toby = self.entrar("beto@gmail.com")
        r = toby.post("/api/publicacion/1/comentar", json={"texto": "@luna ¡mira! @rex <b>ven</b> #playa"})
        self.assertEqual(r.status_code, 200, r.text)
        html = r.json()["html"]
        self.assertIn('<a href="/p/rex" class="mencion">@rex</a>', html)
        self.assertIn("&lt;b&gt;ven&lt;/b&gt;", html)
        self.assertEqual(len(self.avisos(1)), 1, "Luna ya recibe «comentó»: no también «te etiquetó»")
        self.assertEqual(self.avisos(1, "comentario")[0][:12], "Toby comentó")
        self.assertIn("Toby etiquetó a Rex en un comentario", self.avisos(4, "mencion")[0])
        self.assertEqual(self.tags(), [], "los hashtags de los comentarios se enlazan pero no se indexan")
        self.assertIn('<a href="/p/rex" class="mencion">@rex</a>', toby.get("/p/luna").text)

    def test_el_negocio_etiqueta_al_publicar_y_al_responder(self):
        carla = self.entrar("carla@gmail.com")
        r = carla.post("/business/publicar", data={"texto": "Campaña #Vacunas con @toby"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with SessionLocal() as db:
            pid = db.query(Publicacion.id).one()[0]
            db.add(Comentario(publicacion_id=pid, perfil_id=2, texto="¿A qué hora?"))
            db.commit()
        self.assertEqual(len(self.avisos(2, "mencion")), 1)
        carla.post(f"/business/publicacion/{pid}/responder", data={"texto": "Desde las 9, @toby y @rex"})
        self.assertEqual(len(self.avisos(2)), 2, "Toby: la mención de la publicación y «respondió», nada más")
        self.assertEqual(len(self.avisos(4, "mencion")), 1)
        html = carla.get("/business/publicaciones").text
        self.assertIn("ir/personas?a=/hashtag/vacunas", html, "desde Negocios, los enlaces van a las familias")
        self.assertIn("ir/personas?a=/p/rex", html)

    def test_api_de_menciones(self):
        c = TestClient(main.app)
        self.addCleanup(c.close)
        self.assertEqual(c.get("/api/menciones?q=lu").status_code, 401)
        ana = self.entrar("ana@gmail.com")
        handles = [p["handle"] for p in ana.get("/api/menciones").json()["perfiles"]]
        self.assertEqual(handles, ["luna", "mora", "vet-carla"], "sin texto: las propias y las que sigue")
        self.assertEqual([p["handle"] for p in ana.get("/api/menciones?q=@To").json()["perfiles"]], ["toby"])
        self.assertEqual(ana.get("/api/menciones?q=kia").json()["perfiles"], [], "en memoria no se etiqueta")
        vet = ana.get("/api/menciones?q=vet").json()["perfiles"][0]
        self.assertEqual((vet["nombre"], vet["sub"]), ("Vet Carla", "Veterinaria / clínica"))
        self.assertEqual(ana.get("/api/menciones?q=%25' OR 1=1 --").status_code, 200)


class PruebasHashtags(Escenario):
    def publicar(self, perfil_id, texto):
        with SessionLocal() as db:
            post = Publicacion(perfil_id=perfil_id, texto=texto)
            db.add(post)
            db.flush()
            etiquetas.indexar(db, post)
            db.commit()
            return post.id

    def test_pagina_del_hashtag(self):
        uno = self.publicar(1, "Domingo de #Playa con #amigos")
        dos = self.publicar(2, "#playa y sol")
        self.publicar(6, "Recuerdo de la #playa")  # Kiara, en memoria: no sale
        self.publicar(4, "Nada que ver #parque")
        c = TestClient(main.app)
        self.addCleanup(c.close)
        r = c.get("/hashtag/playa")  # pública
        self.assertEqual(r.status_code, 200)
        self.assertIn(f'id="post-{uno}"', r.text)
        self.assertIn(f'id="post-{dos}"', r.text)
        self.assertIn("2 publicaciones", r.text)
        self.assertNotIn("Recuerdo de la", r.text)
        self.assertNotIn("Nada que ver", r.text)
        self.assertIn('href="/hashtag/amigos"', r.text, "hashtags relacionados")
        self.assertLess(r.text.index(f'id="post-{dos}"'), r.text.index(f'id="post-{uno}"'), "las nuevas primero")
        r = c.get("/hashtag/Pláya", follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (308, "/hashtag/playa"))
        self.assertEqual(c.get("/hashtag/123").status_code, 404)
        self.assertIn("Aún nadie usó #gatos", c.get("/hashtag/gatos").text)

    def test_paginas(self):
        for i in range(etiquetas.POR_PAGINA_HASHTAG + 2):
            self.publicar(1, f"Foto {i} #paseo")
        c = TestClient(main.app)
        self.addCleanup(c.close)
        primera, segunda = c.get("/hashtag/paseo").text, c.get("/hashtag/paseo?pagina=2").text
        self.assertEqual(primera.count('class="card publicacion"'), etiquetas.POR_PAGINA_HASHTAG)
        self.assertEqual(segunda.count('class="card publicacion"'), 2)
        self.assertIn("?pagina=2", primera)

    def test_tendencias_y_buscar(self):
        for _ in range(3):
            self.publicar(2, "#paseo")
        self.publicar(2, "#parque #pasto")
        ana = self.entrar("ana@gmail.com")
        inicio = ana.get("/").text
        tarjeta = inicio[inicio.index('class="card card-pad tendencias"'):]
        tarjeta = tarjeta[:tarjeta.index("</section>")]
        self.assertIn("<b>#paseo</b><span class=\"tenue\">3 publicaciones</span>", tarjeta)
        self.assertLess(tarjeta.index('href="/hashtag/paseo"'), tarjeta.index('href="/hashtag/parque"'),
                        "el más usado primero")
        buscar = ana.get("/buscar?q=pas").text
        self.assertIn('href="/hashtag/paseo"', buscar)
        self.assertIn('href="/hashtag/pasto"', buscar)
        self.assertNotIn('href="/hashtag/parque"', buscar)
        r = ana.get("/buscar?q=%23paseo", follow_redirects=False)
        self.assertEqual(r.status_code, 200, "«#paseo» sigue buscando perfiles por tag")
        self.assertIn('href="/hashtag/paseo"', r.text)

    def test_indexar_faltantes_y_borrar(self):
        with SessionLocal() as db:
            db.add_all([Publicacion(id=10, perfil_id=1, texto="Consejo #Salud"),
                        Publicacion(id=11, perfil_id=1, texto="Sin hashtags, solo C#")])
            db.commit()
        ajustar_secuencias()
        with SessionLocal() as db:
            self.assertEqual(etiquetas.indexar_faltantes(db), 1)
            self.assertEqual(etiquetas.indexar_faltantes(db), 0, "no se indexa dos veces")
        self.assertEqual(self.tags(), [(10, "salud")])
        ana = self.entrar("ana@gmail.com")
        self.assertEqual(ana.post("/publicacion/10/eliminar", follow_redirects=False).status_code, 303)
        self.assertEqual(self.tags(), [], "al borrar la publicación se borran sus hashtags")


if __name__ == "__main__":
    unittest.main()
