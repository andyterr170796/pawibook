"""Entorno común de las pruebas: una sola carpeta temporal y una sola configuración para todos los archivos.

Se importa antes que la app: la base, las fotos y los registros van a la carpeta temporal (nunca a pawibook.db)
y no se envían correos ni se llama a OpenAI. cargar_env() no pisa valores ya definidos.

Para probar contra PostgreSQL (como en Azure) define PAWIBOOK_PRUEBAS_PG con la URL de una base VACÍA de pruebas:
    PAWIBOOK_PRUEBAS_PG=postgresql+psycopg://postgres:clave@localhost:5433/pruebas python -m unittest discover -s pruebas
¡Las pruebas borran y recrean todas las tablas de esa base!
"""
import os
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

_temporal = tempfile.TemporaryDirectory(prefix="pawibook-pruebas-", ignore_cleanup_errors=True)
CARPETA = Path(_temporal.name)

os.environ.update({
    "PAWIBOOK_DB": str(CARPETA / "prueba.db"),
    "PAWIBOOK_UPLOADS": str(CARPETA / "uploads"),
    "PAWIBOOK_LOGS": str(CARPETA / "logs"),
    "PAWIBOOK_SECRET_KEY": "clave-de-pruebas-" + "x" * 40,
    "PAWIBOOK_DEMO": "0",
    "PAWIBOOK_MAX_SUBIDA_MB": "1",
    "PAWIBOOK_URL_PUBLICA": "",
    "PAWIBOOK_URL_NEGOCIOS": "",
    "PAWIBOOK_ORIGENES": "",
    "OPENAI_API_KEY": "",
    "RESEND_API_KEY": "",
    "RESEND_FROM": "",
    "RESEND_REPLY_TO": "",
    "PAWIBOOK_PROXY": "",
    "GOOGLE_CLIENT_ID": "",
    "GOOGLE_CLIENT_SECRET": "",
    "FACEBOOK_APP_ID": "",
    "FACEBOOK_APP_SECRET": "",
    "PAWIBOOK_OCULTAR_PROVEEDORES": "",
    "PAWIBOOK_MODELO_FILTRO": "",
    "PAWIBOOK_SUPERADMIN": "",
    "PAWIBOOK_CLARITY_ID": "",
    "PAWIBOOK_VAPID_PUBLICA": "",
    "PAWIBOOK_VAPID_PRIVADA": "",
    "PAWIBOOK_COMUNICADOS": "0",  # los comunicados oficiales se prueban llamando a seed.publicar_comunicados
    "PAWIBOOK_METRICAS_SEG": "0",  # las visitas se guardan solo al llamar a metricas.guardar()
    "PAWIBOOK_DATABASE_URL": os.getenv("PAWIBOOK_PRUEBAS_PG", ""),
})


def ajustar_secuencias():
    """PostgreSQL: tras insertar filas con id fijo, adelanta el contador de cada tabla (en SQLite no hace falta)."""
    from sqlalchemy import text

    from models import ES_SQLITE, Base, engine
    if ES_SQLITE:
        return
    with engine.begin() as con:
        for tabla in Base.metadata.sorted_tables:
            if "id" in tabla.c:
                con.execute(text(f"SELECT setval(pg_get_serial_sequence('{tabla.name}', 'id'), "
                                 f"COALESCE((SELECT MAX(id) FROM {tabla.name}), 0) + 1, false)"))
