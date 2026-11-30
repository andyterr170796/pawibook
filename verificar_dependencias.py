"""Comprueba que las librerías instaladas cumplan las versiones mínimas de requirements.txt.

Los .bat de inicio lo ejecutan antes de arrancar: si falta algo o hay una versión más vieja que la
pedida (por ejemplo, otro programa instaló un uvicorn antiguo), devuelve 1 y el .bat corre
"pip install -r requirements.txt". Solo entiende requisitos de la forma "nombre>=versión".
"""
import os
import re
import sys
from importlib import metadata


def _numeros(version: str) -> tuple:
    partes = []
    for trozo in version.split("."):
        m = re.match(r"\d+", trozo)
        if not m:
            break
        partes.append(int(m.group()))
    return tuple(partes)


def pendientes(ruta: str) -> list:
    faltan = []
    with open(ruta, encoding="utf-8") as f:
        for linea in f:
            linea = linea.split("#", 1)[0].strip()
            m = re.fullmatch(r"([A-Za-z0-9_.\-]+)\s*>=\s*([0-9][0-9A-Za-z.]*)", linea)
            if not m:
                continue
            nombre, minima = m.groups()
            try:
                instalada = metadata.version(nombre)
            except metadata.PackageNotFoundError:
                faltan.append(f"{nombre} (no instalado, se pide >= {minima})")
                continue
            if _numeros(instalada) < _numeros(minima):
                faltan.append(f"{nombre} {instalada} (se pide >= {minima})")
    return faltan


if __name__ == "__main__":
    carpeta = os.path.dirname(os.path.abspath(__file__))
    lista = pendientes(os.path.join(carpeta, "requirements.txt"))
    for item in lista:
        print("  Falta actualizar:", item)
    sys.exit(1 if lista else 0)
