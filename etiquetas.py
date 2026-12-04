"""Etiquetar (@menciones) y hashtags (#tema) en publicaciones y comentarios (pedido del dueño).

- **Etiquetar**: al escribir «@» (o tocar «@ Etiquetar» en el compositor) sale una lista de mascotas y negocios
  (/api/menciones: primero los propios y los que sigue la cuenta) y se inserta su @handle. En el texto se enlaza a su
  perfil solo si existe y no está en memoria (`menciones_validas`, en main.preparar_publicaciones). Cada perfil
  etiquetado recibe un aviso (y push), una vez por publicación o comentario (clave `mencion:p<id>` / `mencion:c<id>`).
  No se avisa a los perfiles de la misma familia que el autor ni a quien ya recibe otro aviso de ese comentario
  («comentó», «respondió»). Máx. MAX_MENCIONES por texto.
- **Hashtags**: #tema se enlaza a /hashtag/{tema} (pública): las publicaciones con ese hashtag, las más nuevas primero.
  Se comparan sin tildes ni mayúsculas (#Vacunación = #vacunacion, `utilidades.normalizar_tag`). `HashtagPublicacion`
  indexa los de cada publicación (los de los comentarios se enlazan pero no se indexan); `indexar_faltantes` completa,
  al iniciar, las publicaciones que no se indexaron (consejos y comunicados de seed.py, publicaciones anteriores).
  «Tendencias»: los más usados en los últimos DIAS_TENDENCIA días (inicio y página del hashtag). En Buscar, una sola
  palabra (con o sin «#») muestra los hashtags que empiezan con ella; «#playa» sigue buscando perfiles con ese tag.
"""
import re
from datetime import datetime, timedelta
from typing import Iterable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

import catalogos as cat
import seguridad
from models import Comentario, HashtagPublicacion, Perfil, Publicacion
from utilidades import emoji_perfil, hashtags_de, menciones_de, normalizar, normalizar_tag

router = APIRouter()
m = None  # módulo principal (main.py); lo fija instalar()

DIAS_TENDENCIA = 7
POR_PAGINA_HASHTAG = 15
MAX_SUGERENCIAS = 8


def instalar(app, modulo_principal):
    global m
    m = modulo_principal
    app.include_router(router)


# =================================================================== al publicar y comentar

def indexar(db, post: Publicacion):
    """Guarda los hashtags de una publicación (ya con id: después de db.flush())."""
    for tag in hashtags_de(post.texto):
        db.add(HashtagPublicacion(publicacion_id=post.id, etiqueta=tag, creado=post.creado or datetime.now()))


def indexar_faltantes(db) -> int:
    """Indexa las publicaciones con «#» que aún no tienen sus hashtags guardados. Devuelve cuántas indexó."""
    ya = select(HashtagPublicacion.publicacion_id)
    n = 0
    for post in db.query(Publicacion).filter(Publicacion.texto.like("%#%"), ~Publicacion.id.in_(ya)):
        tags = hashtags_de(post.texto)
        for tag in tags:
            db.add(HashtagPublicacion(publicacion_id=post.id, etiqueta=tag, creado=post.creado or datetime.now()))
        n += bool(tags)
    db.commit()
    return n


def menciones_validas(db, textos: Iterable[str]) -> set:
    """Los @handle de estos textos que son perfiles visibles (los que se enlazan)."""
    handles = {h for t in textos for h in menciones_de(t)}
    if not handles:
        return set()
    return {h for (h,) in db.query(Perfil.handle).filter(Perfil.handle.in_(handles), Perfil.en_memoria.is_(False))}


def _corto(texto: str, largo: int = 80) -> str:
    texto = " ".join((texto or "").split())
    return texto if len(texto) <= largo else texto[:largo - 1] + "…"


def avisar_menciones(db, texto: str, autor: Perfil, enlace: str, clave: str, donde: str, omitir: Iterable[int] = ()):
    """Aviso a cada perfil etiquetado (no a los de la familia del autor ni a los de `omitir`)."""
    handles = menciones_de(texto)
    if not handles:
        return
    import push
    familia_autor = push.duenos_de(db, autor)
    omitir = set(omitir)
    for pf in db.query(Perfil).filter(Perfil.handle.in_(handles), Perfil.en_memoria.is_(False)):
        if pf.id == autor.id or pf.id in omitir or push.duenos_de(db, pf) & familia_autor:
            continue
        m.notificar(db, pf.id, "mencion", f"{autor.nombre} etiquetó a {pf.nombre} en {donde}: “{_corto(texto)}”",
                    enlace, actor_id=autor.id, clave=f"{clave}:{pf.id}")


def al_publicar(db, post: Publicacion, autor: Perfil):
    """Después de crear una publicación (con id): sus hashtags y los avisos a los etiquetados."""
    indexar(db, post)
    avisar_menciones(db, post.texto, autor, f"/p/{autor.handle}#post-{post.id}", f"mencion:p{post.id}",
                     "una publicación")


def al_comentar(db, c: Comentario, post: Publicacion, autor: Perfil, omitir: Iterable[int] = ()):
    """Después de crear un comentario (con id): avisos a los etiquetados. El autor de la publicación ya recibe
    «comentó» (y los de `omitir`, «respondió»): no se le avisa dos veces."""
    avisar_menciones(db, c.texto, autor, f"/p/{post.autor.handle}#post-{post.id}", f"mencion:c{c.id}",
                     "un comentario", omitir={post.perfil_id, *omitir})


# =================================================================== tendencias y búsqueda

def tendencias(db, cantidad: int = 6) -> list:
    """[(hashtag, publicaciones)] más usados en los últimos DIAS_TENDENCIA días (si hay pocos, en 30 días)."""
    for dias in (DIAS_TENDENCIA, 30):
        filas = (db.query(HashtagPublicacion.etiqueta, func.count(HashtagPublicacion.id))
                 .join(Publicacion, Publicacion.id == HashtagPublicacion.publicacion_id)
                 .join(Perfil, Perfil.id == Publicacion.perfil_id)
                 .filter(HashtagPublicacion.creado >= datetime.now() - timedelta(days=dias),
                         Perfil.en_memoria.is_(False))
                 .group_by(HashtagPublicacion.etiqueta)
                 .order_by(func.count(HashtagPublicacion.id).desc(), HashtagPublicacion.etiqueta)
                 .limit(cantidad).all())
        if len(filas) >= 3:
            break
    return filas


def buscar_hashtags(db, q: str, cantidad: int = 6) -> list:
    """Hashtags que empiezan con la palabra buscada (para Buscar): [(hashtag, publicaciones)]."""
    palabras = (q or "").split()
    t = normalizar_tag(palabras[0]) if len(palabras) == 1 else ""
    if len(t) < 2:
        return []
    return (db.query(HashtagPublicacion.etiqueta, func.count(HashtagPublicacion.id))
            .filter(HashtagPublicacion.etiqueta.like(f"{t}%"))
            .group_by(HashtagPublicacion.etiqueta)
            .order_by(func.count(HashtagPublicacion.id).desc(), HashtagPublicacion.etiqueta)
            .limit(cantidad).all())


# =================================================================== página del hashtag

@router.get("/hashtag/{tag}", response_class=HTMLResponse)
def ver_hashtag(request: Request, tag: str, pagina: int = 1):
    db = m.obtener_db(request)
    t = normalizar_tag(tag)
    if not t:
        raise HTTPException(404)
    if t != tag:  # #Vacunación y #vacunacion son el mismo
        return RedirectResponse(f"/hashtag/{t}" + (f"?pagina={pagina}" if pagina > 1 else ""), 308)
    u = m.usuario_sesion(request, db)
    p = m.perfil_activo(u, db) if u else None
    pagina = max(1, min(pagina, 1000))
    base = (db.query(Publicacion.id)
            .join(HashtagPublicacion, HashtagPublicacion.publicacion_id == Publicacion.id)
            .join(Perfil, Perfil.id == Publicacion.perfil_id)
            .filter(HashtagPublicacion.etiqueta == t, Perfil.en_memoria.is_(False)))
    total = base.count()
    ids = [i for (i,) in base.order_by(Publicacion.creado.desc(), Publicacion.id.desc())
           .offset((pagina - 1) * POR_PAGINA_HASHTAG).limit(POR_PAGINA_HASHTAG)]
    posts = m.consulta_publicaciones(db).filter(Publicacion.id.in_(ids)).all() if ids else []
    posts.sort(key=lambda x: ids.index(x.id))
    m.preparar_publicaciones(db, posts, p)
    con_tag = select(HashtagPublicacion.publicacion_id).where(HashtagPublicacion.etiqueta == t)
    relacionados = (db.query(HashtagPublicacion.etiqueta, func.count(HashtagPublicacion.id))
                    .filter(HashtagPublicacion.publicacion_id.in_(con_tag), HashtagPublicacion.etiqueta != t)
                    .group_by(HashtagPublicacion.etiqueta)
                    .order_by(func.count(HashtagPublicacion.id).desc(), HashtagPublicacion.etiqueta)
                    .limit(8).all())
    return m.render(request, db, "hashtag.html", u, p, tag=t, posts=posts, total=total, pagina=pagina,
                    hay_mas=total > pagina * POR_PAGINA_HASHTAG, relacionados=relacionados,
                    tendencias=tendencias(db), ids_sigo=m.ids_seguidos(db, u.id) if u else set())


# =================================================================== sugerencias al escribir «@»

def _datos(pf: Perfil) -> dict:
    if pf.oficial:
        sub = "Cuenta oficial"
    elif pf.es_mascota:
        especie = cat.ESPECIES.get(pf.especie or "otro", ("Mascota", ""))[0]
        sub = f"Familia {pf.familia} · {especie}" if pf.familia else especie
    else:
        sub = cat.CATEGORIAS_ENTIDAD.get(pf.categoria or "otro", ("Negocio", ""))[0]
    return {"handle": pf.handle, "nombre": pf.nombre, "sub": sub, "foto": pf.foto or "", "emoji": emoji_perfil(pf),
            "verificado": bool(pf.verificada or pf.oficial)}


@router.get("/api/menciones")
def sugerir_menciones(request: Request, q: str = ""):
    """Perfiles para etiquetar: los propios y los que sigue la cuenta primero; sin los que están en memoria."""
    db = m.obtener_db(request)
    u = m.usuario_sesion(request, db)
    if not u:
        raise HTTPException(401, "Inicia sesión para etiquetar.")
    seguridad.limitar(request, "menciones", f"u{u.id}", 300, 60)
    t = re.sub(r"[^a-z0-9 -]", "", normalizar(q).lstrip("@"))[:40].strip()
    propios = {x.id for x in u.mis_perfiles}
    seguidos = m.ids_seguidos(db, u.id)
    consulta = db.query(Perfil).options(selectinload(Perfil.usuario)).filter(Perfil.en_memoria.is_(False))
    if t:
        consulta = consulta.filter(or_(Perfil.handle.like(f"%{t.replace(' ', '-')}%"),
                                       func.lower(Perfil.nombre).like(f"%{t}%")))
    elif propios | seguidos:
        consulta = consulta.filter(Perfil.id.in_(propios | seguidos))
    else:
        return {"perfiles": []}

    def orden(pf):
        cerca = 0 if pf.id in propios else 1 if pf.id in seguidos else 2
        empieza = 0 if not t or pf.handle.startswith(t) or normalizar(pf.nombre).startswith(t) else 1
        return cerca, empieza, not (pf.verificada or pf.oficial), normalizar(pf.nombre)

    candidatos = sorted(consulta.limit(200).all(), key=orden)
    return {"perfiles": [_datos(pf) for pf in candidatos[:MAX_SUGERENCIAS]]}
