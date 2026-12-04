"""Locales reales para mascotas de todo el Perú, tomados de OpenStreetMap, que salen en el mapa sin perfil.

- `python lugares_osm.py` descarga de OpenStreetMap (Overpass) veterinarias, pet shops, peluquerías caninas,
  refugios, hospedajes, parques para perros y restaurantes o cafés que aceptan perros, de todo el país. En Lima y
  Callao el distrito sale de los límites de distrito de OpenStreetMap; en el resto, de la ciudad conocida más
  cercana (catalogos.CIUDADES_PERU) más el distrito de la dirección si lo trae («Cayma, Arequipa»). Guarda
  osm/lugares_peru.json (va en el repositorio, así producción no depende de Overpass, que suele estar saturado).
  Para refrescar: correrlo y publicar.
- osm/restaurantes_pet_friendly.json: restaurantes y cafés que aceptan mascotas según medios y guías públicas
  (OpenStreetMap casi no los marca en el Perú), con su ubicación tomada de OpenStreetMap. Se cargan junto con los
  demás; cada uno dice su fuente.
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
ARCHIVO = os.path.join(BASE_DIR, "osm", "lugares_peru.json")
ARCHIVO_RESTAURANTES = os.path.join(BASE_DIR, "osm", "restaurantes_pet_friendly.json")
ATRIBUCION = "© colaboradores de OpenStreetMap (ODbL)"

ZONA = "-12.53,-77.20,-11.70,-76.75"  # sur, oeste, norte, este: Lima Metropolitana y Callao (distritos exactos)
PAIS = 'area["ISO3166-1"="PE"][admin_level=2]->.pe;'  # todo el Perú
RADIO_CIUDAD_KM = 40  # fuera de Lima: la ciudad conocida más cercana, si está a menos de esto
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


def completar_sin_ciudad(lugares: list) -> int:
    """A los que quedaron sin ciudad (lejos de las ciudades conocidas y sin dirección) les pone su distrito y
    provincia de OpenStreetMap («Pacasmayo, La Libertad»), preguntando en qué área está cada punto (is_in)."""
    faltan = [d for d in lugares if not d["distrito"]]
    if not faltan:
        return 0
    bloques = "".join(f'is_in({d["lat"]},{d["lng"]})->.a;area.a["admin_level"~"^(4|6|8)$"];out tags;'
                      f'make fin n="{i}";out;\n' for i, d in enumerate(faltan))
    elementos = _overpass(f"[out:json][timeout:180];\n{bloques}")["elements"]
    grupo, puestos = {}, 0
    for e in elementos:
        if e.get("type") == "fin":
            i = int(e["tags"]["n"])
            nombre = lambda nivel: (grupo.get(nivel) or "").replace("Provincia de ", "").replace("Departamento de ", "")  # noqa: E731
            partes = [p for p in (nombre("8"), nombre("6") if nombre("6") != nombre("8") else "", nombre("4")) if p]
            if partes:
                faltan[i]["distrito"] = ", ".join(partes[:2])[:LARGOS["distrito"]]
                puestos += 1
            grupo = {}
        elif e.get("type") == "area":
            grupo[e.get("tags", {}).get("admin_level", "")] = e.get("tags", {}).get("name", "")
    return puestos


def descargar():
    from utilidades import distancia_km, normalizar
    print("Descargando locales para mascotas de OpenStreetMap…")
    import catalogos as cat
    filtros = "".join(f'  nwr["{k}"="{v}"](area.pe);\n' for k, v in ETIQUETAS)
    filtros += '  nwr["amenity"~"^(restaurant|cafe)$"]["dog"~"^(yes|leashed|outside)$"](area.pe);\n'
    lugares = _overpass(f"[out:json][timeout:240];\n{PAIS}\n(\n{filtros});\nout center tags;")["elements"]
    s, o, n, e_ = (float(x) for x in ZONA.split(","))
    print(f"  {len(lugares)} encontrados. Descargando los límites de los distritos…")
    distritos = []
    for rel in _overpass(f'[out:json][timeout:180];\nrelation["boundary"="administrative"]["admin_level"="8"]'
                         f'({ZONA});\nout geom;')["elements"]:
        afuera, huecos = _segmentos(rel)
        if afuera and rel.get("tags", {}).get("name"):
            nombre = rel["tags"]["name"]
            distritos.append((DISTRITO_OSM.get(nombre, nombre), rel["bounds"], afuera, huecos))

    def distrito_de(lat, lng, tags):
        if s <= lat <= n and o <= lng <= e_:  # Lima y Callao: límites exactos
            for nombre, b, afuera, huecos in distritos:
                if (b["minlat"] <= lat <= b["maxlat"] and b["minlon"] <= lng <= b["maxlon"]
                        and _dentro(lng, lat, afuera) and not _dentro(lng, lat, huecos)):
                    return nombre
        # Resto del país: la ciudad conocida más cercana (y el distrito de la dirección, si lo trae)
        cerca = min(((distancia_km(lat, lng, c[0], c[1]), nombre) for nombre, c in cat.CIUDADES_PERU.items()))
        ciudad = cerca[1] if cerca[0] <= RADIO_CIUDAD_KM else (tags.get("addr:city") or "").strip()
        parte = (tags.get("addr:district") or tags.get("addr:suburb") or "").strip()
        if parte and ciudad and normalizar(parte) != normalizar(ciudad):
            return f"{parte}, {ciudad}"
        return ciudad or parte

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
             "distrito": distrito_de(lat, lng, t), "telefono": telefono,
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
    print(f"  Ubicando {sum(1 for d in unicos if not d['distrito'])} lugares lejos de las ciudades conocidas…")
    completar_sin_ciudad(unicos)
    unicos.sort(key=lambda d: (d["tipo"], normalizar(d["nombre"])))
    os.makedirs(os.path.dirname(ARCHIVO), exist_ok=True)
    with open(ARCHIVO, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"fuente": ATRIBUCION, "licencia": "https://www.openstreetmap.org/copyright",
                   "zona": "Perú", "generado": date.today().isoformat(),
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
    if os.path.exists(ARCHIVO_RESTAURANTES):  # restaurantes pet friendly según medios (ver arriba)
        with open(ARCHIVO_RESTAURANTES, encoding="utf-8") as f:
            ya = {d["osm_id"] for d in datos}
            datos = datos + [d for d in json.load(f).get("lugares", []) if d["osm_id"] not in ya]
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
                                                  "horario", "descripcion")}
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
