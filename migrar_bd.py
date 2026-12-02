"""Mantiene al día la estructura de la base (SQLite en tu PC, PostgreSQL en Azure).

Uso:  python migrar_bd.py      (también lo ejecuta main.py / produccion.py al iniciar; si no hay nada pendiente
                                no hace nada)

- Tablas nuevas: las crea create_all().
- Columnas nuevas (COLUMNAS_NUEVAS): se agregan con ALTER TABLE.
- SQLite: antes de cambiar algo crea un respaldo pawibook.db-respaldo-AAAA-MM-DD-HHMMSS junto a la base.
  PostgreSQL (Azure): no hay archivo que copiar; Azure guarda copias automáticas del servidor.
"""
import os
import sqlite3
from contextlib import closing
from datetime import datetime

from utilidades import cargar_env

cargar_env()  # PAWIBOOK_DB o PAWIBOOK_DATABASE_URL pueden venir del .env

from sqlalchemy import inspect, text  # noqa: E402

from models import DB_PATH, ES_SQLITE, crear_tablas, engine  # noqa: E402

# (tabla, columna, tipo SQL) agregadas después de la primera versión de la base
COLUMNAS_NUEVAS = [
    ("usuarios", "version_sesion", "INTEGER NOT NULL DEFAULT 0"),  # cerrar sesiones al cambiar la contraseña
    # locales de OpenStreetMap en el mapa (lugares_osm.py)
    ("lugares", "osm_id", "VARCHAR(40)"),
    ("lugares", "telefono", "VARCHAR(60)"),
    ("lugares", "web", "VARCHAR(250)"),
    ("lugares", "horario", "VARCHAR(250)"),
    ("lugares", "oculto", "BOOLEAN NOT NULL DEFAULT FALSE"),
    # mascotas "en memoria" (fallecidas): solo las ve su dueño, en Personal
    ("perfiles", "en_memoria", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("perfiles", "fecha_partida", "DATE"),
    ("perfiles", "mensaje_memoria", "VARCHAR(300)"),
    # moneda del precio en el catálogo (antes el símbolo iba escrito dentro del precio)
    ("productos", "moneda", "VARCHAR(3) NOT NULL DEFAULT 'PEN'"),
    # verificación de negocios con su RUC (solo la ven el negocio y el admin)
    ("perfiles", "ruc", "VARCHAR(11)"),
    ("perfiles", "verificacion", "VARCHAR(12)"),
    ("perfiles", "verificacion_fecha", "TIMESTAMP"),
    ("perfiles", "verificacion_nota", "VARCHAR(300)"),
    # recorridos guiados ya vistos por la cuenta (para no repetirlos en otro dispositivo)
    ("usuarios", "recorridos", "VARCHAR(120) NOT NULL DEFAULT ''"),
    # cuenta oficial «Pawibook» (consejos que salen en el inicio de todos)
    ("perfiles", "oficial", "BOOLEAN NOT NULL DEFAULT FALSE"),
    # apellido de la familia que se muestra en sus mascotas (NULL = se toma del nombre de la cuenta)
    ("usuarios", "apellido", "VARCHAR(40)"),
    # correo confirmado (las cuentas creadas antes con contraseña lo confirman al volver a entrar: ver migrar())
    ("usuarios", "correo_verificado", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("usuarios", "verificacion_enviada", "TIMESTAMP"),  # para no reenviar el enlace solo mientras siga vigente
]

# Rutas que cambiaron de nombre: (antes, ahora). Se corrigen en los enlaces guardados de las notificaciones.
RUTAS_RENOMBRADAS = [
    ("/negocios", "/business"),  # el portal de negocios ahora es business.pawibook.com o /business
]


# Valores guardados que cambiaron de nombre: (tabla, columna, antes, ahora)
VALORES_RENOMBRADOS = [
    ("anuncios", "tipo", "pagado", "comercial"),  # los anuncios dejaron de cobrarse (todos gratis)
    ("anuncios", "tipo", "gratuito", "solidario"),
]


def renombrar_valores() -> int:
    """Pasa los valores guardados con nombres antiguos a los nuevos. Devuelve cuántas filas cambió."""
    tablas = set(inspect(engine).get_table_names())
    cambiados = 0
    with engine.begin() as con:
        for tabla, columna, antes, ahora in VALORES_RENOMBRADOS:  # constantes de este archivo
            if tabla in tablas:
                r = con.execute(text(f"UPDATE {tabla} SET {columna} = :ahora WHERE {columna} = :antes"),
                                {"ahora": ahora, "antes": antes})
                cambiados += r.rowcount or 0
    return cambiados


def pendientes() -> list:
    """Columnas que faltan en la base actual (las tablas que no existen las crea create_all)."""
    insp = inspect(engine)
    tablas = set(insp.get_table_names())
    faltan = []
    for tabla, columna, tipo in COLUMNAS_NUEVAS:
        if tabla in tablas and columna not in {c["name"] for c in insp.get_columns(tabla)}:
            faltan.append((tabla, columna, tipo))
    return faltan


def respaldar() -> str:
    """Copia consistente de SQLite (API de respaldo, incluye lo que esté en el WAL)."""
    destino = f"{DB_PATH}-respaldo-{datetime.now():%Y-%m-%d-%H%M%S}"
    with closing(sqlite3.connect(DB_PATH)) as origen, closing(sqlite3.connect(destino)) as copia:
        origen.backup(copia)
    return destino


def actualizar_enlaces() -> int:
    """Pasa los enlaces guardados con rutas antiguas a las nuevas. Devuelve cuántos cambió."""
    if "notificaciones" not in inspect(engine).get_table_names():
        return 0
    cambiados = 0
    with engine.begin() as con:
        for antes, ahora in RUTAS_RENOMBRADAS:  # constantes de este archivo, no datos de usuarios
            r = con.execute(text(f"UPDATE notificaciones SET enlace = :ahora || substr(enlace, {len(antes) + 1}) "
                                 "WHERE enlace = :antes OR enlace LIKE :debajo"),
                            {"ahora": ahora, "antes": antes, "debajo": antes + "/%"})
            cambiados += r.rowcount or 0
    return cambiados


def migrar_seguimientos() -> int:
    """Seguir pasó de mascota→perfil (tabla "seguimientos") a cuenta→perfil ("seguimientos_cuenta"): copia una
    vez lo que seguía cada mascota a la cuenta de su dueño (sin repetir y sin sus propios perfiles) y renombra la
    tabla vieja a "seguimientos_antiguos" (queda como respaldo). Devuelve cuántos copió."""
    tablas = set(inspect(engine).get_table_names())
    if "seguimientos" not in tablas or "seguimientos_cuenta" not in tablas:
        return 0
    with engine.begin() as con:
        r = con.execute(text(
            "INSERT INTO seguimientos_cuenta (usuario_id, perfil_id, creado) "
            "SELECT yo.usuario_id, s.seguido_id, MIN(s.creado) FROM seguimientos s "
            "JOIN perfiles yo ON yo.id = s.seguidor_id JOIN perfiles otro ON otro.id = s.seguido_id "
            "WHERE otro.usuario_id <> yo.usuario_id AND NOT EXISTS (SELECT 1 FROM seguimientos_cuenta c "
            "WHERE c.usuario_id = yo.usuario_id AND c.perfil_id = s.seguido_id) "
            "GROUP BY yo.usuario_id, s.seguido_id"))
        copiados = r.rowcount or 0
        con.execute(text("ALTER TABLE seguimientos RENAME TO seguimientos_antiguos"))
    return copiados


def separar_monedas() -> int:
    """Los precios guardados antes de existir Producto.moneda traían "S/" escrito ("S/ 45"). Lo quita para que
    no salga dos veces (la moneda ya es soles por defecto). Idempotente: después ya no queda ninguno con "S/"."""
    from utilidades import limpiar_precio
    if "productos" not in inspect(engine).get_table_names():
        return 0
    cambiados = 0
    with engine.begin() as con:
        filas = con.execute(text("SELECT id, precio FROM productos WHERE moneda = 'PEN' AND precio LIKE '%S/%'"))
        for pid, precio in filas.all():
            nuevo = limpiar_precio(precio, "PEN")[:40] or None
            if nuevo != precio:
                con.execute(text("UPDATE productos SET precio = :p WHERE id = :id"), {"p": nuevo, "id": pid})
                cambiados += 1
    return cambiados


def pedir_confirmacion(con) -> int:
    """Una sola vez, al crear usuarios.correo_verificado: antes el registro no confirmaba el correo, así que las
    cuentas creadas con contraseña deben confirmarlo al volver a entrar. Quedan confirmadas las del admin, las demo
    y las que entraron con Google o Facebook (el proveedor ya verificó su correo)."""
    sql = ("UPDATE usuarios SET correo_verificado = FALSE WHERE (es_admin IS NULL OR es_admin = FALSE) "
           "AND email NOT LIKE '%@pawibook.demo'")
    if "cuentas_sociales" in inspect(con).get_table_names():
        sql += " AND NOT EXISTS (SELECT 1 FROM cuentas_sociales c WHERE c.usuario_id = usuarios.id)"
    return con.execute(text(sql)).rowcount or 0


def migrar(silencioso: bool = False) -> bool:
    """Aplica lo pendiente. Devuelve True si cambió algo."""
    if ES_SQLITE and not os.path.exists(DB_PATH):
        crear_tablas()
        return False
    faltan = pendientes()
    ruta = None
    if faltan:
        ruta = respaldar() if ES_SQLITE else None
        with engine.begin() as con:
            for tabla, columna, tipo in faltan:
                con.execute(text(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}"))
            if ("usuarios", "correo_verificado") in {(t, c) for t, c, _ in faltan}:
                pedir_confirmacion(con)
    if ES_SQLITE and not ruta and "seguimientos" in inspect(engine).get_table_names():
        ruta = respaldar()  # antes de pasar los seguimientos a las cuentas
    crear_tablas()
    seguimientos = migrar_seguimientos()
    valores = renombrar_valores()
    enlaces = actualizar_enlaces()
    precios = separar_monedas()
    if not silencioso:
        if ruta:
            print(f"  [migración] Respaldo creado: {os.path.basename(ruta)}")
        if faltan:
            print(f"  [migración] Columnas agregadas: {', '.join(f'{t}.{c}' for t, c, _ in faltan)}")
        if enlaces:
            print(f"  [migración] Enlaces de notificaciones actualizados: {enlaces}")
        if seguimientos:
            print(f"  [migración] Seguimientos pasados a las cuentas de los dueños: {seguimientos}")
        if valores:
            print(f"  [migración] Valores renombrados: {valores}")
        if precios:
            print(f"  [migración] Precios del catálogo sin el símbolo S/: {precios}")
    return bool(faltan or enlaces or seguimientos or valores or precios)


if __name__ == "__main__":
    if not migrar():
        print("La base de datos ya está al día. No se cambió nada.")
