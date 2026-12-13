"""Muestra el manejo de errores sin API key, con un modelo simulado.

Correlo con:  uv run python src/demo_reintento.py

Caso A: el modelo lee una caja de MIL como si fuera por unidad (factor 1). El motor registra
        el campo que falló, reintenta con el error a la vista y el modelo se corrige.
Caso B: el modelo inventa un código que no está en la lista dos veces seguidas y el motor
        devuelve un error estructurado: ese artículo lo cruza una persona.
"""

import json

from modelo_simulado import ModeloSimulado
from motor import procesar

CONSULTA = {
    "codigo_erp": "104512",
    "descripcion_erp": "TORNILLO AUTOPERFORANTE 8 X 1 PUNTA MECHA CABEZA FIJADORA ZINCADO",
    "candidatos": [
        {"codigo_proveedor": "TA-0834", "descripcion": "T.AUTOP. CAB. FIJ. P/MECHA ZINC. 8 x 3/4",
         "unidad": "MIL"},
        {"codigo_proveedor": "TA-0810", "descripcion": "T.AUTOP. CAB. FIJ. P/MECHA ZINC. 8 x 1",
         "unidad": "MIL"},
    ],
}


def respuesta(codigo, factor, score=0.93, estado="SUGERIDO_IA"):
    return json.dumps({
        "codigo_erp": "104512", "codigo_proveedor_sugerido": codigo,
        "factor_conversion_um": factor, "score_confianza": score, "estado_cruce": estado,
        "motivo": "Coinciden tipo, medida 8 x 1, punta mecha y terminación zincada.",
    })


FACTOR_MAL = respuesta("TA-0810", 1)        # MIL leído como unidad: venta a pérdida
BIEN = respuesta("TA-0810", 1000)
CODIGO_INVENTADO = respuesta("TA-0810Z", 1000)

if __name__ == "__main__":
    print("== Caso A: falla el factor de unidad y el reintento lo corrige ==")
    print(json.dumps(procesar(CONSULTA, "groq", llamar=ModeloSimulado([FACTOR_MAL, BIEN])),
                     ensure_ascii=False, indent=2))

    print("\n== Caso B: inventa un código dos veces y devuelve un error estructurado ==")
    print(json.dumps(procesar(CONSULTA, "groq",
                              llamar=ModeloSimulado([CODIGO_INVENTADO, CODIGO_INVENTADO])),
                     ensure_ascii=False, indent=2))
