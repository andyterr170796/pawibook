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


def migrar(silencioso: bool = False) -> bool:
    """Aplica lo pendiente. Devuelve True si cambió algo."""
    if ES_SQLITE and not os.path.exists(DB_PATH):
        crear_tablas()
        return False
    faltan = pendientes()
    if not faltan:
        crear_tablas()
        return False
    ruta = respaldar() if ES_SQLITE else None
    with engine.begin() as con:
        for tabla, columna, tipo in faltan:
            con.execute(text(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}"))
    crear_tablas()
    if not silencioso:
        if ruta:
            print(f"  [migración] Respaldo creado: {os.path.basename(ruta)}")
        print(f"  [migración] Columnas agregadas: {', '.join(f'{t}.{c}' for t, c, _ in faltan)}")
    return True


if __name__ == "__main__":
    if not migrar():
        print("La base de datos ya está al día. No se cambió nada.")
