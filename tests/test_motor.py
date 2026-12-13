"""Pruebas sin API key: corren con  uv run pytest"""

import json
import logging

import pytest
from pydantic import ValidationError

from contratos import Entrada, Salida
from modelo_simulado import ModeloSimulado
from motor import armar_prompt_sistema, procesar
from proveedores import PROVEEDORES, a_formato_google, clasificar_error, datos_proveedor

CANDIDATOS = [
    {"codigo_proveedor": "TA-0834", "descripcion": "T.AUTOP. P/MECHA ZINC. 8 x 3/4",
     "unidad": "MIL"},
    {"codigo_proveedor": "TA-0810", "descripcion": "T.AUTOP. P/MECHA ZINC. 8 x 1",
     "unidad": "MIL"},
]
CONSULTA = {"codigo_erp": "104512",
            "descripcion_erp": "TORNILLO AUTOPERFORANTE 8 X 1 PUNTA MECHA ZINCADO",
            "candidatos": CANDIDATOS}
ENTRADA = Entrada(**CONSULTA)


def salida(**cambios) -> str:
    base = {"codigo_erp": "104512", "codigo_proveedor_sugerido": "TA-0810",
            "factor_conversion_um": 1000, "score_confianza": 0.92,
            "estado_cruce": "SUGERIDO_IA", "motivo": "Coinciden tipo, medida y terminación."}
    return json.dumps({**base, **cambios})


BIEN = salida()
MAL = salida(factor_conversion_um=1, score_confianza=1.4, estado_cruce="CASI_SEGURO")


def campos_con_error(texto: str) -> set:
    with pytest.raises(ValidationError) as info:
        Salida.model_validate_json(texto, context={"entrada": ENTRADA})
    return {e["loc"][0] for e in info.value.errors()}


# --- Contrato de entrada ---------------------------------------------------------
def test_entrada_rechaza_codigo_erp_con_formato_incorrecto():
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "codigo_erp": "10-4512"})


def test_entrada_rechaza_descripcion_sin_texto():
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "descripcion_erp": "12345 / 678"})


def test_entrada_exige_entre_1_y_10_candidatos():
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "candidatos": []})
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "candidatos": [
            {"codigo_proveedor": f"X-{i:02d}", "descripcion": "TORNILLO", "unidad": "UNI"}
            for i in range(11)]})


def test_entrada_rechaza_precios_antes_de_llamar_al_modelo(caplog):
    con_precio = {**CONSULTA, "candidatos": [{**CANDIDATOS[0], "precio": 4120.5}]}
    modelo = ModeloSimulado([BIEN])
    with caplog.at_level(logging.WARNING):
        r = procesar(con_precio, "groq", llamar=modelo)
    assert r["etapa"] == "VALIDACION_ENTRADA" and modelo.llamadas == 0
    assert r["errores"][0]["campo"] == "candidatos.0.precio"
    assert "4120" not in caplog.text  # ningún precio en los logs (riesgo 3 de la PE1)


def test_entrada_rechaza_candidatos_repetidos():
    with pytest.raises(ValidationError):
        Entrada(**{**CONSULTA, "candidatos": [CANDIDATOS[0], CANDIDATOS[0]]})


# --- Contrato de salida ------------------------------------------------------------
def test_salida_valida():
    s = Salida.model_validate_json(BIEN, context={"entrada": ENTRADA})
    assert s.factor_conversion_um == 1000


def test_salida_marca_cada_campo_que_falla():
    assert {"factor_conversion_um", "score_confianza", "estado_cruce"} <= campos_con_error(MAL)


def test_codigo_inventado_falla_en_su_campo():
    assert campos_con_error(salida(codigo_proveedor_sugerido="TA-9999")) == {
        "codigo_proveedor_sugerido"}


def test_factor_tiene_que_salir_de_la_unidad():
    assert campos_con_error(salida(factor_conversion_um=12)) == {"factor_conversion_um"}


def test_score_bajo_exige_revisar():
    assert campos_con_error(salida(score_confianza=0.7)) == {"estado_cruce"}
    Salida.model_validate_json(salida(score_confianza=0.7, estado_cruce="REVISAR"),
                               context={"entrada": ENTRADA})


def test_el_modelo_no_puede_marcar_exacto():
    assert campos_con_error(salida(estado_cruce="EXACTO", score_confianza=1)) == {"estado_cruce"}


def test_sin_coincidencia_va_sin_codigo_ni_factor():
    Salida.model_validate_json(salida(codigo_proveedor_sugerido=None, factor_conversion_um=None,
                                      estado_cruce="SIN_COINCIDENCIA", score_confianza=0.1),
                               context={"entrada": ENTRADA})
    assert "estado_cruce" in campos_con_error(salida(estado_cruce="SIN_COINCIDENCIA",
                                                     score_confianza=0.1))


def test_otro_codigo_erp_es_invalido():
    assert campos_con_error(salida(codigo_erp="999999")) == {"codigo_erp"}


def test_salida_rechaza_campos_inventados():
    assert "precio_sugerido" in campos_con_error(salida(precio_sugerido=10))


# --- Motor ---------------------------------------------------------------------------
def test_prompt_lleva_umbral_y_esquema():
    prompt = armar_prompt_sistema()
    assert "{" + "umbral_revision}" not in prompt and "0.85" in prompt
    assert "factor_conversion_um" in prompt


@pytest.mark.parametrize("proveedor", PROVEEDORES)
def test_ok_en_el_primer_intento_con_cada_proveedor(proveedor):
    r = procesar(CONSULTA, proveedor, llamar=ModeloSimulado([BIEN]))
    assert r["ok"] and r["intentos"] == 1 and r["ruta"] == "LLM"
    assert r["modelo"] == datos_proveedor(proveedor)["modelo"]
    assert r["costo_usd"] > 0


def test_codigos_iguales_se_resuelven_sin_modelo():
    consulta = {**CONSULTA, "candidatos": [
        *CANDIDATOS, {"codigo_proveedor": "104512", "descripcion": "T.AUTOP. 8x1", "unidad": "MIL"}]}
    modelo = ModeloSimulado([BIEN])
    r = procesar(consulta, "groq", llamar=modelo)
    assert r["ok"] and r["ruta"] == "REGLA" and modelo.llamadas == 0
    assert r["salida"]["estado_cruce"] == "EXACTO" and r["salida"]["factor_conversion_um"] == 1000
    assert r["costo_usd"] == 0


def test_reintenta_una_vez_y_se_corrige():
    modelo = ModeloSimulado([MAL, BIEN])
    r = procesar(CONSULTA, "groq", llamar=modelo)
    assert r["ok"] and r["intentos"] == 2 and modelo.llamadas == 2
    assert r["tokens_entrada"] == 1800  # suma los tokens de los dos intentos


def test_el_reintento_le_muestra_al_modelo_el_campo_que_fallo():
    vistos = []

    def modelo(sistema, mensajes, proveedor):
        vistos.append(list(mensajes))
        return (MAL if len(vistos) == 1 else BIEN), 900, 120

    procesar(CONSULTA, "groq", llamar=modelo)
    assert "factor_conversion_um" in vistos[1][-1]["content"]


def test_si_falla_dos_veces_devuelve_error_estructurado():
    r = procesar(CONSULTA, "groq", llamar=ModeloSimulado([MAL, MAL]))
    assert not r["ok"] and r["etapa"] == "VALIDACION_SALIDA" and r["intentos"] == 2
    assert any(e["campo"] == "factor_conversion_um" for e in r["errores"])


def test_acepta_json_envuelto_en_bloque_de_codigo():
    r = procesar(CONSULTA, "anthropic", llamar=ModeloSimulado(["```json\n" + BIEN + "\n```"]))
    assert r["ok"]


def test_proveedor_desconocido_es_error_de_configuracion():
    r = procesar(CONSULTA, "mistral", llamar=ModeloSimulado([BIEN]))
    assert r["etapa"] == "CONFIGURACION"


def test_falta_la_clave(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    r = procesar(CONSULTA, "groq")
    assert r["etapa"] == "CONFIGURACION" and r["errores"][0]["campo"] == "GROQ_API_KEY"


# --- Errores de API ------------------------------------------------------------------
class ErrorFalso(Exception):
    def __init__(self, status_code=None):
        super().__init__("error de prueba")
        self.status_code = status_code


@pytest.mark.parametrize("error, etapa", [
    (ErrorFalso(401), "CONFIGURACION"),
    (ErrorFalso(429), "API_LIMITE"),
    (ConnectionError("sin red"), "API_CONEXION"),
    (TimeoutError("tardó"), "API_CONEXION"),
    (ErrorFalso(500), "API_ERROR"),
])
def test_clasificar_errores_de_api(error, etapa):
    assert clasificar_error(error)[0] == etapa


def test_error_de_api_devuelve_error_estructurado():
    def modelo_sin_red(sistema, mensajes, proveedor):
        raise ConnectionError("sin red")

    r = procesar(CONSULTA, "groq", llamar=modelo_sin_red)
    assert not r["ok"] and r["etapa"] == "API_CONEXION" and r["intentos"] == 1


def test_formato_google_renombra_al_asistente():
    mensajes = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "{}"}]
    assert a_formato_google(mensajes) == [
        {"role": "user", "parts": [{"text": "hola"}]},
        {"role": "model", "parts": [{"text": "{}"}]},
    ]
