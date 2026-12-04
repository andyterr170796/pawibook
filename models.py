"""Modelos de datos de Pawibook (SQLAlchemy).

En tu PC: SQLite (pawibook.db, o la ruta de PAWIBOOK_DB).
En Azure: PostgreSQL con PAWIBOOK_DATABASE_URL, p. ej.
    postgresql+psycopg://usuario:clave@servidor.postgres.database.azure.com:5432/pawibook?sslmode=require
"""
import os
from datetime import date, datetime

from sqlalchemy import (
    BigInteger, Boolean, Column, Date, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, create_engine, event, text,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.getenv("PAWIBOOK_DB") or os.path.join(BASE_DIR, "pawibook.db")
DATABASE_URL = os.getenv("PAWIBOOK_DATABASE_URL", "").strip()
ES_SQLITE = not DATABASE_URL

if ES_SQLITE:
    engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()
else:
    # Pocas conexiones y reutilizadas: la base puede ser compartida (p. ej. el servidor de Zoria, que deja
    # 35 conexiones para todas las apps). Cada visita usa una solo unos milisegundos.
    engine = create_engine(
        DATABASE_URL,
        pool_size=int(os.getenv("PAWIBOOK_DB_CONEXIONES", "5")),
        max_overflow=int(os.getenv("PAWIBOOK_DB_CONEXIONES_EXTRA", "5")),
        pool_timeout=10,      # si todas están ocupadas, espera hasta 10 s y luego da error (no cuelga)
        pool_pre_ping=True,   # descarta conexiones que la base cerró (reinicios, mantenimiento)
        pool_recycle=1800,
    )


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
Base = declarative_base()


class Usuario(Base):
    """Cuenta de acceso (dueño). Una cuenta puede manejar varios perfiles."""
    __tablename__ = "usuarios"
    id = Column(Integer, primary_key=True)
    nombre = Column(String(120), nullable=False)
    email = Column(String(200), unique=True, index=True, nullable=False)
    password_hash = Column(String(300), nullable=False)
    es_admin = Column(Boolean, default=False)
    perfil_activo_id = Column(Integer, nullable=True)
    # Sube al cambiar la contraseña o cerrar las otras sesiones: una cookie con otra versión deja de valer.
    version_sesion = Column(Integer, nullable=False, default=0, server_default="0")
    # Recorridos guiados (driver.js) que la cuenta ya vio, separados por comas: "negocios"
    recorridos = Column(String(120), nullable=False, default="", server_default="")
    # Apellido que se muestra en sus mascotas («Familia Pérez»). NULL = se toma del nombre; "" = no mostrarlo.
    apellido = Column(String(40))
    # El registro con contraseña crea la cuenta sin confirmar: no se puede entrar hasta abrir el enlace que llega
    # al correo. Las cuentas de Google/Facebook, del admin y demo ya vienen confirmadas.
    correo_verificado = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    verificacion_enviada = Column(DateTime)  # último enlace enviado: mientras siga vigente no se manda otro solo
    creado = Column(DateTime, default=datetime.now)

    perfiles = relationship("Perfil", back_populates="usuario", cascade="all, delete-orphan",
                            order_by="Perfil.id")
    # Mascotas de otras cuentas que esta cuenta también cuida (familia.py): ver mis_perfiles
    compartidos = relationship("Perfil", secondary="duenos_mascota", viewonly=True, order_by="Perfil.id")

    @property
    def mis_perfiles(self):
        """Sus perfiles más las mascotas que comparte con otras familias (las que creó otra cuenta y lo invitó)."""
        propios = list(self.perfiles)
        ids = {p.id for p in propios}
        return propios + [p for p in self.compartidos if p.id not in ids]

    def es_dueno(self, pf) -> bool:
        """Creó el perfil o lo cuida como otro dueño (puede usarlo, editarlo y manejar su calendario)."""
        return bool(pf) and (pf.usuario_id == self.id or any(p.id == pf.id for p in self.compartidos))

    @property
    def apellido_familia(self):
        """Apellido con el que se muestran sus mascotas, o None. El nombre completo nunca se muestra."""
        if self.apellido is not None:
            return self.apellido or None
        from utilidades import apellido_de
        return apellido_de(self.nombre)


class TokenRecuperacion(Base):
    """Enlace de un solo uso para restablecer la contraseña. Solo se guarda el SHA-256 del token."""
    __tablename__ = "tokens_recuperacion"
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    token_hash = Column(String(64), unique=True, index=True, nullable=False)
    expira = Column(DateTime, nullable=False)
    usado = Column(DateTime)
    ip = Column(String(64))
    creado = Column(DateTime, default=datetime.now)

    usuario = relationship("Usuario")


class CuentaSocial(Base):
    """Cuenta de Google o Facebook vinculada a un usuario (para entrar sin contraseña)."""
    __tablename__ = "cuentas_sociales"
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    proveedor = Column(String(20), nullable=False)  # social.PROVEEDORES
    sujeto = Column(String(255), nullable=False)    # id de la persona en el proveedor (no cambia)
    email = Column(String(200))
    creado = Column(DateTime, default=datetime.now)
    __table_args__ = (UniqueConstraint("proveedor", "sujeto"),)

    usuario = relationship("Usuario")


class Perfil(Base):
    """Perfil público: una mascota o una entidad (veterinaria, tienda, refugio...)."""
    __tablename__ = "perfiles"
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    tipo = Column(String(20), nullable=False)  # 'mascota' | 'entidad'
    handle = Column(String(60), unique=True, index=True, nullable=False)
    nombre = Column(String(120), nullable=False)
    foto = Column(String(200))
    portada = Column(String(200))
    descripcion = Column(Text, default="")
    pais = Column(String(80), default="Perú")
    ciudad = Column(String(120), default="")
    distrito = Column(String(120), default="")
    lat = Column(Float)
    lng = Column(Float)
    mostrar_en_mapa = Column(Boolean, default=True)
    creado = Column(DateTime, default=datetime.now)

    # --- Mascota ---
    especie = Column(String(40))
    raza = Column(String(120))
    sexo = Column(String(10))  # 'macho' | 'hembra'
    fecha_nacimiento = Column(Date)
    edad_aprox = Column(Integer)  # años, si no se conoce el cumpleaños
    tags = Column(Text, default="")
    busca_pareja = Column(Boolean, default=False)
    # "En memoria" (falleció): el perfil pasa al espacio Personal de su dueño y nadie más lo ve
    en_memoria = Column(Boolean, default=False, nullable=False)
    fecha_partida = Column(Date)
    mensaje_memoria = Column(String(300))

    # --- Entidad ---
    categoria = Column(String(40))
    direccion = Column(String(250))
    horario = Column(String(250))
    telefono = Column(String(60))
    email_contacto = Column(String(200))
    web = Column(String(250))
    verificada = Column(Boolean, default=False)
    # Verificación con el RUC (SUNAT): el negocio lo envía desde su panel y un admin lo revisa. El RUC no se
    # muestra a las familias (el RUC 10 lleva el DNI del dueño). verificacion: 'pendiente' | 'rechazada' | None
    ruc = Column(String(11))
    verificacion = Column(String(12))
    verificacion_fecha = Column(DateTime)
    verificacion_nota = Column(String(300))
    # Cuenta oficial «Pawibook» (seed.asegurar_cuenta_oficial): la maneja el admin desde Negocios y sus
    # publicaciones salen en el inicio de todas las familias, la sigan o no.
    oficial = Column(Boolean, default=False, nullable=False)

    usuario = relationship("Usuario", back_populates="perfiles")
    publicaciones = relationship("Publicacion", back_populates="autor", cascade="all, delete-orphan")

    @property
    def es_mascota(self):
        return self.tipo == "mascota"

    @property
    def es_entidad(self):
        return self.tipo == "entidad"

    @property
    def familia(self):
        """Mascotas: apellido de su familia («Familia Pérez»), para distinguir a las que se llaman igual."""
        return self.usuario.apellido_familia if self.tipo == "mascota" and self.usuario else None

    @property
    def presente(self):
        """Mascota que no está en memoria: la que se usa, se busca, se sigue y recibe recordatorios."""
        return self.tipo == "mascota" and not self.en_memoria

    @property
    def lista_tags(self):
        """Mascotas: tags. Restaurantes pet friendly: claves de AMENIDADES_PET_FRIENDLY."""
        return [t.strip() for t in (self.tags or "").split(",") if t.strip()]


class DuenoMascota(Base):
    """Otra cuenta que también es dueña de una mascota (la invitó quien creó el perfil, que la administra).
    Puede usarla, editar su perfil, manejar su calendario y ver su chat y sus notas; no puede eliminarla,
    marcarla en memoria ni invitar o quitar a otros."""
    __tablename__ = "duenos_mascota"
    __table_args__ = (UniqueConstraint("perfil_id", "usuario_id"),)
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    creado = Column(DateTime, default=datetime.now)

    usuario = relationship("Usuario")


class InvitacionMascota(Base):
    """Enlace de un solo uso para sumarse como dueño de una mascota (vence a los familia.DIAS_INVITACION).
    Solo se guarda el SHA-256 del token. Con `email`, solo esa cuenta puede aceptarla."""
    __tablename__ = "invitaciones_mascota"
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    creada_por = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    token_hash = Column(String(64), unique=True, index=True, nullable=False)
    email = Column(String(200))
    expira = Column(DateTime, nullable=False)
    usada = Column(DateTime)
    creado = Column(DateTime, default=datetime.now)


class MensajeFamilia(Base):
    """Chat privado entre los dueños de una mascota."""
    __tablename__ = "mensajes_familia"
    __table_args__ = {"sqlite_autoincrement": True}
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    texto = Column(String(1000), nullable=False)
    creado = Column(DateTime, default=datetime.now)

    usuario = relationship("Usuario")


class LecturaFamilia(Base):
    """Hasta qué mensaje leyó cada dueño el chat de una mascota (para el número de mensajes sin leer)."""
    __tablename__ = "lecturas_familia"
    __table_args__ = (UniqueConstraint("perfil_id", "usuario_id"),)
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    ultimo_id = Column(Integer, nullable=False, default=0)


class NotaMascota(Base):
    """Nota compartida entre los dueños de una mascota (alergias, medicinas, horarios). Las fijadas van arriba."""
    __tablename__ = "notas_mascota"
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    texto = Column(String(1000), nullable=False)
    fijada = Column(Boolean, default=False, nullable=False)
    creado = Column(DateTime, default=datetime.now)

    usuario = relationship("Usuario")


class Seguimiento(Base):
    """La cuenta (el dueño) sigue a un perfil: una mascota o un negocio. El inicio, las historias, los cumpleaños
    de amigos y los avisos de perdidos usan lo que sigue la cuenta, no la mascota activa. Antes era mascota→perfil
    (tabla "seguimientos"); migrar_bd.migrar_seguimientos() lo pasó a esta tabla."""
    __tablename__ = "seguimientos_cuenta"
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    creado = Column(DateTime, default=datetime.now)
    __table_args__ = (UniqueConstraint("usuario_id", "perfil_id"),)

    usuario = relationship("Usuario")
    perfil = relationship("Perfil")


class Publicacion(Base):
    __tablename__ = "publicaciones"
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    texto = Column(Text, default="")
    imagen = Column(String(200))
    creado = Column(DateTime, default=datetime.now, index=True)

    autor = relationship("Perfil", back_populates="publicaciones")
    likes = relationship("MeGusta", cascade="all, delete-orphan")
    comentarios = relationship("Comentario", cascade="all, delete-orphan", order_by="Comentario.creado")


class HashtagPublicacion(Base):
    """Hashtags de cada publicación (etiquetas.py), normalizados (sin tildes ni mayúsculas): para /hashtag/{tema} y
    las tendencias. `creado` = fecha de la publicación."""
    __tablename__ = "hashtags_publicacion"
    __table_args__ = (UniqueConstraint("publicacion_id", "etiqueta", name="uq_hashtag_publicacion"),)
    id = Column(Integer, primary_key=True)
    publicacion_id = Column(Integer, ForeignKey("publicaciones.id", ondelete="CASCADE"), index=True, nullable=False)
    etiqueta = Column(String(50), index=True, nullable=False)
    creado = Column(DateTime, default=datetime.now, index=True)


class MeGusta(Base):
    __tablename__ = "me_gusta"
    id = Column(Integer, primary_key=True)
    publicacion_id = Column(Integer, ForeignKey("publicaciones.id", ondelete="CASCADE"), index=True, nullable=False)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), nullable=False)
    creado = Column(DateTime, default=datetime.now)
    __table_args__ = (UniqueConstraint("publicacion_id", "perfil_id"),)


class Comentario(Base):
    __tablename__ = "comentarios"
    id = Column(Integer, primary_key=True)
    publicacion_id = Column(Integer, ForeignKey("publicaciones.id", ondelete="CASCADE"), index=True, nullable=False)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), nullable=False)
    texto = Column(Text, nullable=False)
    creado = Column(DateTime, default=datetime.now)

    autor = relationship("Perfil")
    corazones = relationship("MeGustaComentario", cascade="all, delete-orphan", passive_deletes=True)


class MeGustaComentario(Base):
    """Corazón en un comentario (uno por perfil)."""
    __tablename__ = "me_gusta_comentarios"
    id = Column(Integer, primary_key=True)
    comentario_id = Column(Integer, ForeignKey("comentarios.id", ondelete="CASCADE"), index=True, nullable=False)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), nullable=False)
    creado = Column(DateTime, default=datetime.now)
    __table_args__ = (UniqueConstraint("comentario_id", "perfil_id"),)


class Historia(Base):
    """Foto que se ve 24 horas arriba del inicio. Al vencer se borra con su foto (main.limpiar_historias)."""
    __tablename__ = "historias"
    # AUTOINCREMENT: no reutilizar ids (las claves de las notificaciones los citan)
    __table_args__ = {"sqlite_autoincrement": True}
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    imagen = Column(String(200), nullable=False)
    texto = Column(String(150), default="")
    creado = Column(DateTime, default=datetime.now, index=True)
    expira = Column(DateTime, index=True, nullable=False)

    autor = relationship("Perfil")
    vistas = relationship("VistaHistoria", cascade="all, delete-orphan", passive_deletes=True)


class VistaHistoria(Base):
    """Quién vio una historia (como su mascota activa) y si le dio corazón."""
    __tablename__ = "vistas_historias"
    id = Column(Integer, primary_key=True)
    historia_id = Column(Integer, ForeignKey("historias.id", ondelete="CASCADE"), index=True, nullable=False)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), nullable=False)
    me_gusta = Column(Boolean, default=False, nullable=False)
    creado = Column(DateTime, default=datetime.now)
    __table_args__ = (UniqueConstraint("historia_id", "perfil_id"),)

    perfil = relationship("Perfil")


class Evento(Base):
    """Evento del calendario de una mascota (cita veterinaria, vacuna, etc.)."""
    __tablename__ = "eventos"
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    tipo = Column(String(30), nullable=False)
    titulo = Column(String(200), nullable=False)
    fecha = Column(Date, nullable=False, index=True)
    hora = Column(String(5))  # 'HH:MM'
    lugar = Column(String(200))
    notas = Column(Text)
    alerta_dias = Column(Integer)  # None = sin alerta; 0 = el mismo día
    alerta_enviada = Column(Boolean, default=False)
    creado = Column(DateTime, default=datetime.now)

    mascota = relationship("Perfil")


class Lugar(Base):
    """Lugares del mapa que no son perfiles: los que agrega el admin y los locales de OpenStreetMap (lugares_osm.py)."""
    __tablename__ = "lugares"
    id = Column(Integer, primary_key=True)
    nombre = Column(String(150), nullable=False)
    tipo = Column(String(30), nullable=False)  # clave de catalogos.TIPOS_LUGAR
    direccion = Column(String(250))
    distrito = Column(String(120))
    descripcion = Column(Text)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    creado = Column(DateTime, default=datetime.now)
    osm_id = Column(String(40), index=True)  # "node/123": vino de OpenStreetMap (lo actualiza lugares_osm.cargar)
    telefono = Column(String(60))
    web = Column(String(250))
    horario = Column(String(250))
    oculto = Column(Boolean, default=False, nullable=False)  # el admin lo quitó del mapa (p. ej. cerró)


class Anuncio(Base):
    """Anuncio de un negocio (gratis por ahora): comercial (promociones, productos...) o solidario (adopción,
    caridad, campañas). `plan` es la duración (catalogos.DURACIONES_ANUNCIO)."""
    __tablename__ = "anuncios"
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    tipo = Column(String(20), nullable=False)  # 'comercial' | 'solidario'
    categoria = Column(String(40), nullable=False)
    titulo = Column(String(120), nullable=False)
    texto = Column(Text, default="")
    imagen = Column(String(200))
    enlace = Column(String(300))
    plan = Column(String(30))
    fecha_inicio = Column(Date)
    fecha_fin = Column(Date)
    estado = Column(String(20), default="pendiente")  # pendiente | activo | pausado | rechazado
    impresiones = Column(Integer, default=0)
    clics = Column(Integer, default=0)
    creado = Column(DateTime, default=datetime.now)

    anunciante = relationship("Perfil")


class Notificacion(Base):
    __tablename__ = "notificaciones"
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    actor_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), nullable=True)
    tipo = Column(String(30), nullable=False)
    texto = Column(String(400), nullable=False)
    enlace = Column(String(300))
    clave = Column(String(120), index=True)  # evita duplicados (recordatorios, cumpleaños)
    leida = Column(Boolean, default=False)
    creado = Column(DateTime, default=datetime.now, index=True)

    perfil = relationship("Perfil", foreign_keys=[perfil_id])
    actor = relationship("Perfil", foreign_keys=[actor_id])


class ReportePerdido(Base):
    """Aviso de mascota perdida (la busca su familia) o encontrada (alguien la tiene y busca a su familia)."""
    __tablename__ = "reportes_perdidos"
    # AUTOINCREMENT: un id borrado no se reutiliza, así las claves de notificación y los enlaces viejos
    # (/perdidos/{id}) nunca apuntan a otro aviso.
    __table_args__ = {"sqlite_autoincrement": True}
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    autor_id = Column(Integer, ForeignKey("perfiles.id", ondelete="SET NULL"), nullable=True)
    mascota_id = Column(Integer, ForeignKey("perfiles.id", ondelete="SET NULL"), index=True, nullable=True)
    tipo = Column(String(12), nullable=False)  # 'perdido' | 'encontrado'
    estado = Column(String(12), default="activo", index=True)  # 'activo' | 'resuelto'
    nombre = Column(String(120), default="")
    especie = Column(String(40))
    raza = Column(String(120))
    sexo = Column(String(10))
    color = Column(String(150))  # color y señas particulares
    descripcion = Column(Text, default="")
    foto = Column(String(200))
    fecha = Column(Date)  # visto por última vez / encontrado
    hora = Column(String(5))
    distrito = Column(String(120))
    referencia = Column(String(250))
    lat = Column(Float)  # redondeadas (~100 m)
    lng = Column(Float)
    telefono = Column(String(60))
    recompensa = Column(String(120))
    resuelto_en = Column(DateTime)
    creado = Column(DateTime, default=datetime.now, index=True)

    autor = relationship("Perfil", foreign_keys=[autor_id])
    mascota = relationship("Perfil", foreign_keys=[mascota_id])

    @property
    def es_perdido(self):
        return self.tipo == "perdido"

    @property
    def activo(self):
        return self.estado == "activo"

    @property
    def foto_mostrar(self):
        """Foto del aviso o, si no subieron una, la del perfil de la mascota."""
        return self.foto or (self.mascota.foto if self.mascota else None)


class InteresPareja(Base):
    __tablename__ = "interes_pareja"
    id = Column(Integer, primary_key=True)
    de_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    para_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    creado = Column(DateTime, default=datetime.now)
    __table_args__ = (UniqueConstraint("de_id", "para_id"),)


class MascotaAdopcion(Base):
    """Mascota que un refugio (o centro de adopción u ONG) da en adopción. La publica desde Pawibook Negocios."""
    __tablename__ = "adopciones"
    # AUTOINCREMENT: los enlaces /adopciones/{id} y las claves de notificación nunca apuntan a otra mascota.
    __table_args__ = {"sqlite_autoincrement": True}
    id = Column(Integer, primary_key=True)
    refugio_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    nombre = Column(String(120), nullable=False)
    especie = Column(String(40), nullable=False)
    raza = Column(String(120))
    sexo = Column(String(10))
    nacimiento_aprox = Column(Date)  # se calcula de la edad que indica el refugio; así la edad no queda vieja
    tamano = Column(String(20))  # catalogos.TAMANOS
    foto = Column(String(200))
    descripcion = Column(Text, default="")
    requisitos = Column(Text, default="")
    vacunado = Column(Boolean, default=False)
    desparasitado = Column(Boolean, default=False)
    esterilizado = Column(Boolean, default=False)
    estado = Column(String(20), default="disponible", index=True)  # disponible | reservado | adoptado
    adoptado_en = Column(DateTime)
    creado = Column(DateTime, default=datetime.now, index=True)

    refugio = relationship("Perfil")

    @property
    def disponible(self):
        return self.estado == "disponible"

    @property
    def edad_meses(self):
        if not self.nacimiento_aprox:
            return None
        hoy = date.today()
        n = self.nacimiento_aprox
        return max(0, (hoy.year - n.year) * 12 + (hoy.month - n.month) - (1 if hoy.day < n.day else 0))


class SolicitudAdopcion(Base):
    """Una familia pide adoptar una mascota. El refugio la ve en Pawibook Negocios con sus datos de contacto."""
    __tablename__ = "solicitudes_adopcion"
    id = Column(Integer, primary_key=True)
    adopcion_id = Column(Integer, ForeignKey("adopciones.id", ondelete="CASCADE"), index=True, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    telefono = Column(String(60))
    mensaje = Column(Text, default="")
    estado = Column(String(20), default="nueva", index=True)  # nueva | aceptada | rechazada | cerrada
    respondida = Column(DateTime)
    creado = Column(DateTime, default=datetime.now)
    __table_args__ = (UniqueConstraint("adopcion_id", "usuario_id"),)

    adopcion = relationship("MascotaAdopcion")
    usuario = relationship("Usuario")


class Producto(Base):
    """Producto o servicio del catálogo de un negocio (se ve en su perfil público)."""
    __tablename__ = "productos"
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    tipo = Column(String(20), default="producto")  # catalogos.TIPOS_PRODUCTO
    nombre = Column(String(120), nullable=False)
    descripcion = Column(Text, default="")
    precio = Column(String(40))  # texto libre sin el símbolo: "45", "Desde 30", "Gratis" (utilidades.precio_texto)
    moneda = Column(String(3), nullable=False, default="PEN", server_default="PEN")  # catalogos.MONEDAS
    imagen = Column(String(200))
    disponible = Column(Boolean, default=True)
    creado = Column(DateTime, default=datetime.now)

    negocio = relationship("Perfil")


class Resena(Base):
    """Calificación (1 a 5 estrellas) que una familia deja a un negocio, con un comentario opcional y la respuesta
    pública del negocio. Una por cuenta y negocio (se puede editar). Quien califica se muestra como
    «La familia de…» (main.nombre_familia): el nombre del dueño nunca se muestra."""
    __tablename__ = "resenas"
    __table_args__ = (UniqueConstraint("perfil_id", "usuario_id"), {"sqlite_autoincrement": True})
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    estrellas = Column(Integer, nullable=False)
    texto = Column(Text, default="")
    respuesta = Column(Text)  # respuesta pública del negocio
    respondida = Column(DateTime)
    creado = Column(DateTime, default=datetime.now, index=True)
    editado = Column(DateTime)

    negocio = relationship("Perfil")
    usuario = relationship("Usuario")


class AgendaCitas(Base):
    """Cómo recibe citas un negocio: días, turnos de mañana y tarde, duración de cada cita, cupos por turno y los
    servicios que se pueden reservar (citas.py). `horario` es JSON: {"0": {"am": ["09:00", "13:00"],
    "pm": ["15:00", "19:00"]}, ...} con 0 = lunes; un turno que falta = no atiende."""
    __tablename__ = "agendas_citas"
    id = Column(Integer, primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), unique=True, nullable=False)
    activa = Column(Boolean, default=False, nullable=False)
    duracion = Column(Integer, default=30, nullable=False)  # minutos (catalogos.DURACIONES_CITA)
    cupos = Column(Integer, default=1, nullable=False)      # citas a la misma hora
    dias_adelante = Column(Integer, default=30, nullable=False)  # hasta cuántos días adelante se reserva
    horario = Column(Text, default="{}")
    servicios = Column(Text, default="")  # uno por línea
    indicaciones = Column(String(300), default="")  # p. ej. «Trae su carnet de vacunas»
    actualizado = Column(DateTime, default=datetime.now)

    negocio = relationship("Perfil")


class Cita(Base):
    """Una familia pide una cita a un negocio para un día y hora libres; el negocio la confirma o dice que no
    puede. Confirmada, se agrega al calendario de la mascota (evento_id)."""
    __tablename__ = "citas"
    # AUTOINCREMENT: las claves de notificación (cita:{id}) nunca apuntan a otra cita
    __table_args__ = {"sqlite_autoincrement": True}
    id = Column(Integer, primary_key=True)
    negocio_id = Column(Integer, ForeignKey("perfiles.id", ondelete="CASCADE"), index=True, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    mascota_id = Column(Integer, ForeignKey("perfiles.id", ondelete="SET NULL"), nullable=True)
    servicio = Column(String(120), nullable=False)
    fecha = Column(Date, nullable=False, index=True)
    hora = Column(String(5), nullable=False)  # 'HH:MM'
    duracion = Column(Integer, nullable=False, default=30)
    telefono = Column(String(60))
    mensaje = Column(String(600), default="")
    # pendiente | confirmada | rechazada | cancelada (catalogos.ESTADOS_CITA)
    estado = Column(String(20), default="pendiente", nullable=False, index=True)
    nota_negocio = Column(String(300))  # motivo o indicación del negocio al responder o cancelar
    cancelada_por = Column(String(10))  # 'familia' | 'negocio'
    respondida = Column(DateTime)
    evento_id = Column(Integer)  # evento del calendario de la mascota (se borra si la cita se cancela)
    creado = Column(DateTime, default=datetime.now)

    negocio = relationship("Perfil", foreign_keys=[negocio_id])
    usuario = relationship("Usuario")
    mascota = relationship("Perfil", foreign_keys=[mascota_id])

    @property
    def inicio(self):
        h, m = (int(x) for x in self.hora.split(":"))
        return datetime(self.fecha.year, self.fecha.month, self.fecha.day, h, m)


class VistaPublicacion(Base):
    """Qué publicaciones ya le salieron a una cuenta en su inicio: las ya vistas bajan para que primen las nuevas
    (main.ordenar_inicio). Se borran a los 90 días."""
    __tablename__ = "vistas_publicaciones"
    __table_args__ = (UniqueConstraint("usuario_id", "publicacion_id"),)
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    publicacion_id = Column(Integer, ForeignKey("publicaciones.id", ondelete="CASCADE"), nullable=False)
    primera_vez = Column(DateTime, nullable=False, default=datetime.now, index=True)


class EnvioFormulario(Base):
    """Idempotencia: cada formulario que crea algo (perfil, negocio, publicación, aviso, cita) lleva una clave de un
    solo uso (main.clave_envio). La primera vez se guarda aquí junto con lo creado, en la misma transacción; si el
    mismo formulario llega otra vez (doble toque, conexión lenta), la clave ya existe (restricción única, también
    entre peticiones simultáneas) y se vuelve a `destino` sin crear nada. Se borran a los 7 días."""
    __tablename__ = "envios_formulario"
    id = Column(Integer, primary_key=True)
    clave = Column(String(40), unique=True, nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    destino = Column(String(300))
    creado = Column(DateTime, default=datetime.now, index=True)


class SuscripcionPush(Base):
    """Un navegador que aceptó las notificaciones push (push.py). `portal` = de qué portal recibe avisos:
    personas (sus mascotas) o negocios (sus negocios), porque cada uno vive en su propia dirección."""
    __tablename__ = "suscripciones_push"
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    portal = Column(String(10), nullable=False, default="personas")
    endpoint = Column(String(1000), unique=True, nullable=False)
    p256dh = Column(String(200), nullable=False)
    auth = Column(String(100), nullable=False)
    creado = Column(DateTime, default=datetime.now)


class VisitaDiaria(Base):
    """Páginas vistas por día, ruta («/p/{handle}», no cada perfil), tipo de dispositivo y si había sesión
    (metricas.py). Sin cookies ni datos de la persona: solo contadores."""
    __tablename__ = "metricas_visitas"
    __table_args__ = (UniqueConstraint("fecha", "ruta", "dispositivo", "sesion"),)
    id = Column(Integer, primary_key=True)
    fecha = Column(Date, nullable=False, index=True)
    ruta = Column(String(120), nullable=False)
    dispositivo = Column(String(10), nullable=False)  # movil | pc | tablet | bot
    sesion = Column(Boolean, nullable=False, default=False)
    vistas = Column(Integer, nullable=False, default=0)


class VisitanteDiario(Base):
    """Un visitante (que no es bot) por día, para contar visitantes únicos y sus equipos. `huella` es un HMAC de la
    IP y el navegador con una clave que cambia cada día: no se puede volver a la IP ni seguir a la persona de un
    día a otro. Se borran a los metricas.RETENCION_DIAS días."""
    __tablename__ = "metricas_visitantes"
    __table_args__ = (UniqueConstraint("fecha", "huella"),)
    id = Column(Integer, primary_key=True)
    fecha = Column(Date, nullable=False, index=True)
    huella = Column(String(16), nullable=False)
    dispositivo = Column(String(10), nullable=False)
    sistema = Column(String(20), nullable=False)
    navegador = Column(String(30), nullable=False)


class UsoPawiDiario(Base):
    """Consultas y costo de Pawi por día y dispositivo, sin identificar a la persona."""
    __tablename__ = "metricas_pawi"

    fecha = Column(Date, primary_key=True)
    dispositivo = Column(String(10), primary_key=True)
    consultas = Column(Integer, nullable=False)
    costo_nanousd = Column(BigInteger, nullable=False)
    llamadas_sin_costo = Column(Integer, nullable=False)


def crear_tablas():
    Base.metadata.create_all(engine)
