"""Crea (o actualiza) la base de Pawibook dentro de un servidor PostgreSQL existente. Se puede repetir sin daño.

Lo usa azure/lanzar.ps1 (fase "base"). Recibe todo por variables de entorno, para que ninguna clave quede escrita:
    PG_HOST, PG_ADMIN_USUARIO, PG_ADMIN_CLAVE     servidor y su administrador (p. ej. el de Zoria)
    PG_APP_USUARIO, PG_APP_CLAVE                  usuario propio de Pawibook (se crea si no existe)
    PG_APP_BASE                                   nombre de la base (pawibook)
    PG_APP_CONEXIONES                             tope de conexiones del usuario (10)
    PG_SSLMODE                                    require en Azure; disable para el PostgreSQL local de pruebas

Aislamiento: el usuario de Pawibook solo puede conectarse y crear tablas en SU base. Las tablas de otras
bases del servidor (Zoria) son de su dueño y no le dan permisos a nadie más, así que no puede leerlas.
"""
import os
import sys
import time

import psycopg
from psycopg import sql

INTENTOS = 8          # la regla temporal del firewall de Azure puede tardar en aplicarse
ESPERA_SEGUNDOS = 15


def variable(nombre: str, defecto: str = None) -> str:
    valor = os.getenv(nombre, defecto)
    if valor is None or not str(valor).strip():
        sys.exit(f"Falta la variable {nombre}")
    return str(valor).strip()


def conectar(base: str, usuario: str, clave: str):
    """Conecta reintentando mientras el firewall se abre. Una clave incorrecta no se reintenta."""
    for intento in range(1, INTENTOS + 1):
        try:
            return psycopg.connect(host=variable("PG_HOST"), port=int(os.getenv("PG_PUERTO", "5432")), dbname=base,
                                   user=usuario, password=clave, sslmode=os.getenv("PG_SSLMODE", "require"),
                                   connect_timeout=15, autocommit=True)
        except psycopg.OperationalError as e:
            detalle = " ".join(str(e).split())  # psycopg no incluye la clave en el mensaje
            if "password authentication failed" in detalle:
                sys.exit(f"ERROR: la clave del usuario '{usuario}' no es correcta (el servidor la rechazó).")
            if intento == INTENTOS:
                sys.exit(f"ERROR: no se pudo conectar a la base '{base}' como '{usuario}': {detalle}")
            print(f"  aún no conecta (intento {intento} de {INTENTOS}); espero {ESPERA_SEGUNDOS} s a que el "
                  f"firewall se aplique... [{detalle[:160]}]", flush=True)
            time.sleep(ESPERA_SEGUNDOS)


def main():
    admin, admin_clave = variable("PG_ADMIN_USUARIO"), variable("PG_ADMIN_CLAVE")
    app, app_clave = variable("PG_APP_USUARIO", "pawibook_app"), variable("PG_APP_CLAVE")
    base = variable("PG_APP_BASE", "pawibook")
    tope = int(variable("PG_APP_CONEXIONES", "10"))

    with conectar("postgres", admin, admin_clave) as con:
        existe_rol = con.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app,)).fetchone()
        orden = "ALTER" if existe_rol else "CREATE"
        con.execute(sql.SQL(orden + " ROLE {} WITH LOGIN PASSWORD {} CONNECTION LIMIT {}").format(
            sql.Identifier(app), sql.Literal(app_clave), sql.Literal(tope)))
        print(f"usuario {app}: {'actualizado' if existe_rol else 'creado'} (máximo {tope} conexiones)")
        if not con.execute("SELECT 1 FROM pg_database WHERE datname = %s", (base,)).fetchone():
            con.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(base)))
            print(f"base {base}: creada")
        else:
            print(f"base {base}: ya existía")
        con.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(base)))
        con.execute(sql.SQL("GRANT CONNECT, TEMPORARY ON DATABASE {} TO {}").format(
            sql.Identifier(base), sql.Identifier(app)))

    with conectar(base, admin, admin_clave) as con:
        con.execute(sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(sql.Identifier(app)))
    print("permisos: el usuario de Pawibook puede crear sus tablas en su base")

    with conectar(base, app, app_clave) as con:  # comprobación final con el usuario de Pawibook
        con.execute("CREATE TABLE IF NOT EXISTS _comprobacion (id int)")
        con.execute("DROP TABLE _comprobacion")
    print("comprobación: el usuario de Pawibook se conecta y puede crear tablas. Listo.")


if __name__ == "__main__":
    main()
