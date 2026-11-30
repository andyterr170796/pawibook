"""Arranque de Pawibook en producción (Azure Container Apps). Es el comando del contenedor (ver Dockerfile).

1. Comprueba la configuración obligatoria (si falta algo, no arranca: mejor un error claro que una web a medias).
2. Migra la base (tablas y columnas nuevas) y crea el administrador en el primer arranque.
3. Levanta uvicorn detrás del proxy de Azure (HTTPS lo termina Azure; aquí llega HTTP con X-Forwarded-*).

Obligatorias (secretos del Container App):
    PAWIBOOK_DATABASE_URL   postgresql+psycopg://pawibook_app:CLAVE@servidor:5432/pawibook?sslmode=require
    PAWIBOOK_SECRET_KEY     >= 32 caracteres aleatorios (firma las cookies: si cambia, se cierran las sesiones)
    PAWIBOOK_ADMIN_EMAIL / PAWIBOOK_ADMIN_PASSWORD   cuenta administradora del primer arranque
    PAWIBOOK_URL_PUBLICA / PAWIBOOK_URL_NEGOCIOS     https://pawibook.com y https://business.pawibook.com
Con valor por defecto aquí: PAWIBOOK_PROXY=azure, PAWIBOOK_LOGS=consola, PAWIBOOK_DEMO=0.
Opcionales: RESEND_API_KEY, RESEND_FROM, OPENAI_API_KEY, PAWIBOOK_MODELO, PAWIBOOK_UPLOADS (/datos/uploads).
"""
import os
import sys

OBLIGATORIAS = ("PAWIBOOK_DATABASE_URL", "PAWIBOOK_SECRET_KEY", "PAWIBOOK_ADMIN_EMAIL", "PAWIBOOK_ADMIN_PASSWORD",
                "PAWIBOOK_URL_PUBLICA", "PAWIBOOK_URL_NEGOCIOS")


def configuracion_incompleta() -> list:
    faltan = [v for v in OBLIGATORIAS if not os.getenv(v, "").strip()]
    if os.getenv("PAWIBOOK_DATABASE_URL", "").strip().startswith("sqlite"):
        faltan.append("PAWIBOOK_DATABASE_URL (en Azure tiene que ser PostgreSQL: el disco del contenedor se borra)")
    return faltan


if __name__ == "__main__":
    faltan = configuracion_incompleta()
    if faltan:
        sys.exit("Pawibook no arranca: faltan variables -> " + ", ".join(faltan))
    os.environ.setdefault("PAWIBOOK_PROXY", "azure")
    os.environ.setdefault("PAWIBOOK_LOGS", "consola")
    os.environ.setdefault("PAWIBOOK_DEMO", "0")

    import uvicorn

    import main

    main.inicializar()
    print(f"Pawibook listo: {main.url_publica()} y {main.url_publica_negocios()}", flush=True)
    # forwarded_allow_ips="*": el proxy de Azure es quien conecta; así llega bien el esquema https. La IP del
    # visitante NO se toma de aquí sino de seguridad.ip_cliente (última IP de X-Forwarded-For).
    uvicorn.run(main.app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")), proxy_headers=True,
                forwarded_allow_ips="*", server_header=False, access_log=False)
