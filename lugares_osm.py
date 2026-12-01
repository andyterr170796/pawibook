"""Locales reales para mascotas en Lima y Callao, tomados de OpenStreetMap, que salen en el mapa sin perfil.

- `python lugares_osm.py` descarga de OpenStreetMap (Overpass) veterinarias, pet shops, peluquerías caninas,
  refugios, hospedajes, parques para perros y restaurantes o cafés que aceptan perros; calcula el distrito de
  cada uno con los límites de distrito de OpenStreetMap y guarda osm/lugares_lima.json (va en el repositorio,
  así producción no depende de Overpass, que suele estar saturado). Para refrescar: correrlo y publicar.
- Al arrancar, main.inicializar() llama a `cargar()`: agrega o actualiza esos lugares en la tabla `lugares`
  (por `osm_id`), quita los que ya no están en el archivo y omite los que ya tienen perfil en Pawibook (mismo
  nombre a menos de 300 m). Los que el admin oculta (`Lugar.oculto`) siguen ocultos.

Datos © colaboradores de OpenStreetMap, licencia ODbL: https://www.openstreetmap.org/copyright
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ARCHIVO = os.path.join(BASE_DIR, "osm", "lugares_lima.json")
ATRIBUCION = "© colaboradores de OpenStreetMap (ODbL)"

ZONA = "-12.53,-77.20,-11.70,-76.75"  # sur, oeste, norte, este: Lima Metropolitana y Callao
SERVIDORES = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
              "https://overpass.kumi.systems/api/interpreter"]

# (clave, valor) de OpenStreetMap -> tipo de Lugar (catalogos.TIPOS_LUGAR)
ETIQUETAS = {
    ("amenity", "veterinary"): "veterinaria",
    ("shop", "pet"): "tienda",
    ("shop", "pet_grooming"): "grooming",
    ("amenity", "animal_shelter"): "refugio",
    ("amenity", "animal_boarding"): "hospedaje",
    ("leisure", "dog_park"): "parque_canino",
}
DISTRITO_OSM = {"Lima": "Cercado de Lima"}  # en OpenStreetMap el distrito de Lima se llama solo "Lima"
DIAS = {"Mo": "Lu", "Tu": "Ma", "We": "Mi", "Th": "Ju", "Fr": "Vi", "Sa": "Sá", "Su": "Do", "PH": "Feriados",
        "off": "cerrado", "closed": "cerrado"}
LARGOS = {"nombre": 150, "direccion": 250, "distrito": 120, "telefono": 60, "web": 250, "horario": 250}


# =================================================================== descarga (se corre a mano)

def _overpass(consulta: str) -> dict:
    ultimo = None
    for intento in range(3):
        for url in SERVIDORES:
            try:
                req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": consulta}).encode(),
                                             headers={"User-Agent": "lugares-mascotas/1.0"})
                with urllib.request.urlopen(req, timeout=200) as r:
                    return json.load(r)
            except Exception as e:  # Overpass responde 429/502/504 cuando está saturado
                ultimo = e
                print(f"  {url}: {str(e)[:80]} (reintento)")
                time.sleep(10 * (intento + 1))
    raise SystemExit(f"OpenStreetMap no respondió: {ultimo}")


def _segmentos(relacion: dict):
    """Bordes de un distrito como lista de segmentos ((lon, lat), (lon, lat)), por separado los de afuera y huecos."""
    afuera, huecos = [], []
    for m in relacion.get("members", []):
        geo = m.get("geometry")
        if m.get("type") != "way" or not geo:
            continue
        puntos = [(g["lon"], g["lat"]) for g in geo]
        (huecos if m.get("role") == "inner" else afuera).extend(zip(puntos, puntos[1:]))
    return afuera, huecos


def _dentro(x: float, y: float, segmentos) -> bool:
    """Regla par-impar: funciona con los segmentos sueltos, sin tener que unir los anillos del contorno."""
    adentro = False
    for (x1, y1), (x2, y2) in segmentos:
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            adentro = not adentro
    return adentro


def _horario(texto: str) -> str:
    texto = texto.replace("24/7", "24 horas").replace(";", " ·")
    return re.sub(r"\b(Mo|Tu|We|Th|Fr|Sa|Su|PH|off|closed)\b", lambda m: DIAS[m.group(1)], texto)


def _web(url: str) -> str:
    url = (url or "").strip().split(";")[0].strip()
    if url and not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    return url if re.match(r"^https?://[\w.-]+\.[a-z]{2,}([/?#][^\s<>\"']*)?$", url, re.I) else ""


def descargar():
    from utilidades import distancia_km, normalizar
    print("Descargando locales para mascotas de OpenStreetMap…")
    filtros = "".join(f'  nwr["{k}"="{v}"]({ZONA});\n' for k, v in ETIQUETAS)
    filtros += f'  nwr["amenity"~"^(restaurant|cafe)$"]["dog"~"^(yes|leashed|outside)$"]({ZONA});\n'
    lugares = _overpass(f"[out:json][timeout:180];\n(\n{filtros});\nout center tags;")["elements"]
    print(f"  {len(lugares)} encontrados. Descargando los límites de los distritos…")
    distritos = []
    for rel in _overpass(f'[out:json][timeout:180];\nrelation["boundary"="administrative"]["admin_level"="8"]'
                         f'({ZONA});\nout geom;')["elements"]:
        afuera, huecos = _segmentos(rel)
        if afuera and rel.get("tags", {}).get("name"):
            nombre = rel["tags"]["name"]
            distritos.append((DISTRITO_OSM.get(nombre, nombre), rel["bounds"], afuera, huecos))

    def distrito_de(lat, lng):
        for nombre, b, afuera, huecos in distritos:
            if (b["minlat"] <= lat <= b["maxlat"] and b["minlon"] <= lng <= b["maxlon"]
                    and _dentro(lng, lat, afuera) and not _dentro(lng, lat, huecos)):
                return nombre
        return ""

    resultado = []
    for e in lugares:
        t = e.get("tags", {})
        nombre = " ".join((t.get("name") or "").split())
        lat, lng = (e["lat"], e["lon"]) if "lat" in e else (e["center"]["lat"], e["center"]["lon"])
        tipo = next((v for (k, val), v in ETIQUETAS.items() if t.get(k) == val), None)
        if not tipo and t.get("amenity") in ("restaurant", "cafe"):
            tipo = "restaurante"
        if not nombre or not tipo:
            continue  # sin nombre no le sirve a nadie en el mapa
        calle = " ".join(x for x in (t.get("addr:street"), t.get("addr:housenumber")) if x)
        telefono = (t.get("phone") or t.get("contact:phone") or "").split(";")[0].strip()
        d = {"osm_id": f"{e['type']}/{e['id']}", "nombre": nombre, "tipo": tipo, "direccion": calle,
             "distrito": distrito_de(lat, lng), "telefono": telefono,
             "web": _web(t.get("website") or t.get("contact:website") or ""),
             "horario": _horario(t.get("opening_hours") or ""), "lat": round(lat, 6), "lng": round(lng, 6)}
        resultado.append({k: (v[:LARGOS[k]] if k in LARGOS else v) for k, v in d.items()})

    # El mismo local cargado dos veces (punto y edificio): queda el que trae más datos
    resultado.sort(key=lambda d: -sum(bool(d[k]) for k in ("direccion", "telefono", "web", "horario")))
    unicos = []
    for d in resultado:
        if not any(normalizar(d["nombre"]) == normalizar(u["nombre"])
                   and distancia_km(d["lat"], d["lng"], u["lat"], u["lng"]) < 0.05 for u in unicos):
            unicos.append(d)
    unicos.sort(key=lambda d: (d["tipo"], normalizar(d["nombre"])))
    os.makedirs(os.path.dirname(ARCHIVO), exist_ok=True)
    with open(ARCHIVO, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"fuente": ATRIBUCION, "licencia": "https://www.openstreetmap.org/copyright",
                   "zona": "Lima Metropolitana y Callao", "generado": date.today().isoformat(),
                   "lugares": unicos}, f, ensure_ascii=False, indent=1)
    conteo = {}
    for d in unicos:
        conteo[d["tipo"]] = conteo.get(d["tipo"], 0) + 1
    sin_distrito = sum(1 for d in unicos if not d["distrito"])
    print(f"Guardados {len(unicos)} lugares en {os.path.relpath(ARCHIVO, BASE_DIR)}: {conteo}. "
          f"Sin distrito: {sin_distrito}.")


# =================================================================== carga en la base (al arrancar)

def cargar(db) -> dict:
    """Pone en la tabla `lugares` los locales de osm/lugares_lima.json. Devuelve cuántos agregó, cambió y quitó."""
    from models import Lugar, Perfil
    from utilidades import distancia_km, normalizar
    if not os.path.exists(ARCHIVO):
        return {}
    with open(ARCHIVO, encoding="utf-8") as f:
        datos = json.load(f).get("lugares", [])
    con_perfil = [(normalizar(e.nombre), e.lat, e.lng) for e in db.query(Perfil).filter(
        Perfil.tipo == "entidad", Perfil.lat.isnot(None), Perfil.lng.isnot(None))]
    actuales = {l.osm_id: l for l in db.query(Lugar).filter(Lugar.osm_id.isnot(None))}
    cuenta = {"agregados": 0, "cambiados": 0, "quitados": 0}
    vigentes = set()
    for d in datos:
        nombre = normalizar(d["nombre"])
        if any(n == nombre and distancia_km(d["lat"], d["lng"], lat, lng) < 0.3 for n, lat, lng in con_perfil):
            continue  # ya está en Pawibook con su perfil (y su información al día)
        vigentes.add(d["osm_id"])
        campos = {k: (d.get(k) or None) for k in ("nombre", "tipo", "direccion", "distrito", "telefono", "web",
                                                  "horario")}
        campos.update({k: (v[:LARGOS[k]] if v and k in LARGOS else v) for k, v in campos.items()})
        campos.update(lat=d["lat"], lng=d["lng"])
        lugar = actuales.get(d["osm_id"])
        if lugar is None:
            db.add(Lugar(osm_id=d["osm_id"], **campos))
            cuenta["agregados"] += 1
        elif any(getattr(lugar, k) != v for k, v in campos.items()):
            for k, v in campos.items():
                setattr(lugar, k, v)
            cuenta["cambiados"] += 1
    for osm_id, lugar in actuales.items():
        if osm_id not in vigentes:
            db.delete(lugar)
            cuenta["quitados"] += 1
    db.commit()
    return cuenta


if __name__ == "__main__":
    sys.path.insert(0, BASE_DIR)
    descargar()
