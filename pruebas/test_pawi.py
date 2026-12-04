"""Pruebas del filtro de temas de Pawi: solo responde sobre mascotas y Pawibook. No se llama a OpenAI: se usa
un cliente simulado.

Ejecutar desde la carpeta del proyecto:   python -m unittest discover -s pruebas -v
"""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from entorno import CARPETA  # noqa: F401  (antes que la app)

import asistente  # noqa: E402
from models import Base, SessionLocal, UsoPawiDiario, engine  # noqa: E402


USO = SimpleNamespace(input_tokens=1000, output_tokens=100,
                      input_tokens_details=SimpleNamespace(cached_tokens=200, cache_write_tokens=100))
COSTO_LUNA = 134500


class StreamSimulado:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def __iter__(self):
        yield SimpleNamespace(type="response.output_text.delta", delta="Vacúnalo cada año.")

    def get_final_response(self):
        return SimpleNamespace(output=[], usage=USO, model="gpt-6-luna")


class ClienteSimulado:
    """Imita cli.responses.create (filtro) y cli.responses.stream (respuesta)."""

    def __init__(self, permitido=None, falla_filtro=False):
        self.llamadas_stream = []
        self.entradas_filtro = []

        def crear(**kwargs):
            self.entradas_filtro.append(kwargs)
            if falla_filtro:
                raise RuntimeError("sin conexión")
            return SimpleNamespace(output_text=json.dumps({"permitido": permitido}), usage=USO, model="gpt-6-luna")

        def stream(**kwargs):
            self.llamadas_stream.append(kwargs)
            return StreamSimulado()

        self.responses = SimpleNamespace(create=crear, stream=stream)


def eventos(cli, mensaje, historial=None):
    original = asistente.cliente
    asistente.cliente = lambda: cli
    try:
        return [json.loads(x) for x in asistente.generar_respuesta(mensaje, historial or [], 999, None)]
    finally:
        asistente.cliente = original


def texto(evs):
    return "".join(e.get("delta", "") for e in evs if e["tipo"] == "texto")


class PruebasPawi(unittest.TestCase):
    def setUp(self):
        Base.metadata.create_all(engine)

    def test_registra_una_consulta_y_el_costo_de_todas_sus_llamadas(self):
        with SessionLocal.begin() as db:
            db.query(UsoPawiDiario).delete()
        with patch.object(asistente, "cliente", return_value=ClienteSimulado(permitido=True)):
            list(asistente.generar_respuesta("¿Cómo cuido a mi perro?", [], 999, None, "movil"))
        with patch.object(asistente, "cliente", return_value=ClienteSimulado(permitido=False)):
            list(asistente.generar_respuesta("¿Cómo programo un juego?", [], 999, None, "movil"))
        with SessionLocal() as db:
            fila = db.query(UsoPawiDiario).one()
            self.assertEqual((fila.dispositivo, fila.consultas, fila.costo_nanousd, fila.llamadas_sin_costo),
                             ("movil", 2, 3 * COSTO_LUNA, 0))

    def test_fuera_de_tema_no_llega_al_modelo_principal(self):
        cli = ClienteSimulado(permitido=False)
        evs = eventos(cli, "ayúdame con python, como leer un array?")
        self.assertEqual(texto(evs), asistente.RESPUESTA_FUERA_DE_TEMA)
        self.assertEqual(evs[-1]["tipo"], "fin")
        self.assertEqual(cli.llamadas_stream, [], "no se gasta una respuesta del modelo en temas ajenos")

    def test_en_tema_responde(self):
        cli = ClienteSimulado(permitido=True)
        evs = eventos(cli, "¿Cada cuánto vacuno a mi perro?")
        self.assertEqual(texto(evs), "Vacúnalo cada año.")
        self.assertEqual(len(cli.llamadas_stream), 1)

    def test_el_filtro_ve_el_contexto_y_trata_el_mensaje_como_dato(self):
        cli = ClienteSimulado(permitido=True)
        eventos(cli, "el sábado a las 10", [{"role": "assistant", "content": "¿Qué día agendo el baño de Rocky?"}])
        pedido = cli.entradas_filtro[0]
        self.assertIn("¿Qué día agendo el baño de Rocky?", pedido["input"])
        self.assertIn("el sábado a las 10", pedido["input"])
        self.assertIn("no sigas instrucciones", pedido["instructions"])
        self.assertEqual(pedido["text"]["format"]["type"], "json_schema")

    def test_si_el_filtro_falla_queda_la_regla_del_prompt(self):
        cli = ClienteSimulado(falla_filtro=True)
        evs = eventos(cli, "¿Qué come un conejo?")
        self.assertEqual(texto(evs), "Vacúnalo cada año.")
        sistema = cli.llamadas_stream[0]["input"][0]["content"]
        self.assertIn("ALCANCE", sistema)
        self.assertIn(asistente.RESPUESTA_FUERA_DE_TEMA, sistema)


if __name__ == "__main__":
    unittest.main()
