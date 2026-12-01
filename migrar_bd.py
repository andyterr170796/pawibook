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
]

# Rutas que cambiaron de nombre: (antes, ahora). Se corrigen en los enlaces guardados de las notificaciones.
RUTAS_RENOMBRADAS = [
    ("/negocios", "/business"),  # el portal de negocios ahora es business.pawibook.com o /business
]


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
    crear_tablas()
    enlaces = actualizar_enlaces()
    if not silencioso:
        if ruta:
            print(f"  [migración] Respaldo creado: {os.path.basename(ruta)}")
        if faltan:
            print(f"  [migración] Columnas agregadas: {', '.join(f'{t}.{c}' for t, c, _ in faltan)}")
        if enlaces:
            print(f"  [migración] Enlaces de notificaciones actualizados: {enlaces}")
    return bool(faltan or enlaces)


if __name__ == "__main__":
    if not migrar():
        print("La base de datos ya está al día. No se cambió nada.")
