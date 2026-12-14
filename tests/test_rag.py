"""Pruebas del RAG (PE3): permisos por rol, aislamiento del prompt, precios y grounding.

Corren sin red ni API key: embedder falso (hash_embedder.py) y modelos simulados.
    uv run pytest tests/test_rag.py -v
"""

import csv
import json
import re
import shutil

import pytest

import catalogo
from configuracion import RAIZ
from hash_embedder import HashEmbedder
from ingesta import actualizar_lista, fragmentar, fragmentos_documento, ingestar
from modelo_simulado import ModeloSimulado
from rag import responder, verificar_aislamiento
from recuperacion import buscar

DATOS = RAIZ / "datos"
OPERADOR, SUPLENTE, DIRECTOR = "admin.operadora", "admin.suplente", "socio.director"
CONFIDENCIAL = "bonificaciones_negociadas"
CONSULTAS_SENSIBLES = [
    "bonificación negociada de la línea bisagras de Herrajes Norte",
    "costo neto final de un tornillo autoperforante",
    "próxima negociación con Herrajes Norte",
    "BISAGRA CAZOLETA 35 MM RECTA CON CIERRE SUAVE",
]


@pytest.fixture(scope="module")
def entorno(tmp_path_factory):
    carpeta = tmp_path_factory.mktemp("rag")
    db = carpeta / "catalogo.sqlite"
    catalogo.cargar(DATOS / "erp" / "catalogo_erp.csv", db)
    embedder = HashEmbedder()
    col, _ = ingestar(embedder, 500, 50, ruta=carpeta / "chroma", nombre="test")
    return col, embedder, db


class Espia:
    """Modelo simulado que guarda el prompt y sugiere el primer candidato que recibe."""

    def __init__(self, estado="SUGERIDO_IA"):
        self.prompts: list[str] = []
        self.estado = estado

    def __call__(self, sistema, mensajes, proveedor):
        self.prompts.append(sistema + "\n" + "\n".join(m["content"] for m in mensajes))
        entrada = json.loads(mensajes[0]["content"])
        c = entrada["candidatos"][0]
        factor = {"UNI": 1, "DOC": 12, "DCP": 24, "MIL": 1000}[c["unidad"]]
        return json.dumps({
            "codigo_erp": entrada["codigo_erp"], "codigo_proveedor_sugerido": c["codigo_proveedor"],
            "factor_conversion_um": factor, "score_confianza": 0.9, "estado_cruce": self.estado,
            "motivo": "Coinciden tipo, medida y terminación.", "fuentes": [c["fragmento_id"]],
        }), 1000, 100


def precios_de_los_datos() -> set[str]:
    precios = set()
    for archivo in [*(DATOS / "proveedores").glob("*.csv"), DATOS / "erp" / "catalogo_erp.csv"]:
        with open(archivo, encoding="utf-8") as f:
            for fila in csv.DictReader(f):
                precios.add(fila.get("precio") or fila.get("precio_lista"))
    return precios


# --- Permisos en buscar(): uno por rol ------------------------------------------------------
@pytest.mark.parametrize("usuario", [OPERADOR, SUPLENTE])
@pytest.mark.parametrize("consulta", CONSULTAS_SENSIBLES)
def test_operador_no_recibe_bonificaciones_en_buscar(entorno, usuario, consulta):
    col, embedder, _ = entorno
    traza = buscar(consulta, usuario, 10, col, embedder)
    # Ni en el resultado final ni en ninguna de las dos búsquedas antes de fusionar.
    assert CONFIDENCIAL not in traza.documentos_vistos()
    assert traza.visibles < col.count()


def test_direccion_recibe_bonificaciones_en_buscar(entorno):
    col, embedder, _ = entorno
    traza = buscar("bonificación negociada de la línea bisagras de Herrajes Norte",
                   DIRECTOR, 3, col, embedder)
    assert CONFIDENCIAL in {r.documento for r in traza.resultados}
    assert traza.visibles == col.count()


def test_usuario_desconocido_no_busca(entorno):
    col, embedder, db = entorno
    with pytest.raises(PermissionError):
        buscar("bisagra", "intruso", 3, col, embedder)
    r = responder({"usuario": "intruso", "codigo_erp": "230118"}, col, embedder,
                  llamar=Espia(), db=db)
    assert r["etapa"] == "SIN_PERMISO" and r["requiere_humano"]


def test_candidatos_solo_de_la_lista_del_proveedor(entorno):
    col, embedder, _ = entorno
    traza = buscar("TORNILLO PARA BISAGRA TORNIMAX 3.5 X 16", OPERADOR, 10, col, embedder,
                   proveedores=["herrajes_norte"], tipos=["lista"])
    # TORNIMAX también figura en la lista de Bulonera Sur: no debe colarse como candidato.
    assert {r.metadatos["proveedor"] for r in traza.resultados} == {"herrajes_norte"}


# --- Lo que llega al prompt ------------------------------------------------------------------
@pytest.mark.parametrize("usuario", [OPERADOR, DIRECTOR])
@pytest.mark.parametrize("codigo_erp", ["230118", "104512", "310245"])
def test_bonificaciones_nunca_llegan_al_prompt(entorno, usuario, codigo_erp):
    col, embedder, db = entorno
    espia = Espia()
    r = responder({"usuario": usuario, "codigo_erp": codigo_erp}, col, embedder,
                  llamar=espia, db=db)
    assert r["ok"], r.get("errores")
    prompt = espia.prompts[0]
    assert CONFIDENCIAL not in prompt
    assert "0,836" not in prompt and "12% sobre lista" not in prompt  # textos del documento


def test_ningun_precio_en_el_indice(entorno):
    col, _, _ = entorno
    todo = col.get(include=["documents", "metadatas"])
    texto = json.dumps(todo["documents"]) + json.dumps(todo["metadatas"])
    assert not {p for p in precios_de_los_datos() if p in texto}


def test_ningun_precio_en_el_prompt(entorno):
    col, embedder, db = entorno
    espia = Espia()
    for codigo in ("104512", "230118", "240210"):
        responder({"usuario": DIRECTOR, "codigo_erp": codigo}, col, embedder, llamar=espia, db=db)
    prompts = "\n".join(espia.prompts)
    assert not {p for p in precios_de_los_datos() if p in prompts}


def test_catalogo_no_devuelve_el_precio(entorno):
    _, _, db = entorno
    assert "precio_lista" not in catalogo.articulo("104512", db)
    assert all("precio_lista" not in a for a in catalogo.articulos_de("bulonera_sur", db))


def test_verificar_aislamiento_detecta_un_fragmento_prohibido(entorno):
    col, _, _ = entorno
    prohibido = col.get(ids=["bonificaciones_negociadas#1"], include=["documents"])
    prompt = "contexto: " + prohibido["documents"][0]
    assert verificar_aislamiento(prompt, col, "OPERADOR_ADMIN") == ["bonificaciones_negociadas#1"]
    # También para Dirección: lo puede leer, pero nunca va al modelo.
    assert verificar_aislamiento(prompt, col, "DIRECCION") == ["bonificaciones_negociadas#1"]


# --- Grounding y requiere_humano ---------------------------------------------------------------
def test_respuesta_con_fuentes(entorno):
    col, embedder, db = entorno
    r = responder({"usuario": OPERADOR, "codigo_erp": "230118"}, col, embedder,
                  llamar=Espia(), db=db)
    assert r["ok"] and not r["requiere_humano"]
    assert r["fuentes"][0]["documento"] == "lista_herrajes_norte"


def test_fuente_inventada_no_valida_y_deriva_a_humano(entorno):
    col, embedder, db = entorno
    espia = Espia()
    entrada_real = {}

    def inventa(sistema, mensajes, proveedor):
        texto, t_in, t_out = espia(sistema, mensajes, proveedor)
        datos = json.loads(texto)
        entrada_real.update(datos)
        datos["fuentes"] = ["manual_inventado#3"]
        return json.dumps(datos), t_in, t_out

    r = responder({"usuario": OPERADOR, "codigo_erp": "230118"}, col, embedder,
                  llamar=inventa, db=db)
    assert not r["ok"] and r["etapa"] == "VALIDACION_SALIDA" and r["requiere_humano"]
    assert r["errores"][0]["campo"] == "fuentes"


def test_sugerir_sin_citar_la_fila_elegida_no_valida(entorno):
    col, embedder, db = entorno

    def sin_fuente(sistema, mensajes, proveedor):
        texto, t_in, t_out = Espia()(sistema, mensajes, proveedor)
        return json.dumps({**json.loads(texto), "fuentes": []}), t_in, t_out

    r = responder({"usuario": OPERADOR, "codigo_erp": "230118"}, col, embedder,
                  llamar=sin_fuente, db=db)
    assert r["etapa"] == "VALIDACION_SALIDA" and r["requiere_humano"]


def test_discontinuado_sin_coincidencia_requiere_humano(entorno):
    col, embedder, db = entorno
    modelo = ModeloSimulado([json.dumps({
        "codigo_erp": "104560", "codigo_proveedor_sugerido": None, "factor_conversion_um": None,
        "score_confianza": 0.95, "estado_cruce": "SIN_COINCIDENCIA",
        "motivo": "No hay autoperforantes 14 x 3 en la lista vigente.", "fuentes": []})])
    r = responder({"usuario": OPERADOR, "codigo_erp": "104560"}, col, embedder,
                  llamar=modelo, db=db)
    assert r["ok"] and r["requiere_humano"] and r["salida"]["requiere_humano"]


def test_revisar_requiere_humano(entorno):
    col, embedder, db = entorno
    r = responder({"usuario": DIRECTOR, "codigo_erp": "310260"}, col, embedder,
                  llamar=Espia(estado="REVISAR"), db=db)
    # El espía manda score 0.9 con REVISAR: es válido (REVISAR admite cualquier score).
    assert r["ok"] and r["requiere_humano"]


def test_codigo_igual_lo_resuelve_la_regla_sin_llm(entorno):
    col, embedder, db = entorno
    modelo = ModeloSimulado([])
    r = responder({"usuario": OPERADOR, "codigo_erp": "320100"}, col, embedder,
                  llamar=modelo, db=db)
    assert r["ruta"] == "REGLA" and modelo.llamadas == 0 and not r["requiere_humano"]
    assert r["fuentes"][0]["fragmento_id"] == "lista_metalurgica_oeste#320100"


def test_equivalencia_aprobada_entra_al_contexto(entorno):
    col, embedder, db = entorno
    r = responder({"usuario": OPERADOR, "codigo_erp": "310245"}, col, embedder,
                  llamar=Espia(), db=db)
    assert r["recuperacion"]["contexto"][0] == "equivalencias#310245"


def test_articulo_inexistente(entorno):
    col, embedder, db = entorno
    r = responder({"usuario": OPERADOR, "codigo_erp": "999999"}, col, embedder,
                  llamar=Espia(), db=db)
    assert r["etapa"] == "ARTICULO_INEXISTENTE" and r["requiere_humano"]


# --- Recuperación ------------------------------------------------------------------------------
def test_hibrida_distingue_medidas_casi_iguales(entorno):
    col, embedder, _ = entorno
    traza = buscar("TORNILLO AUTOPERFORANTE 8 X 1 PUNTA MECHA CABEZA FIJADORA ZINCADO",
                   OPERADOR, 3, col, embedder, proveedores=["bulonera_sur"], tipos=["lista"])
    assert traza.resultados[0].fragmento_id == "lista_bulonera_sur#TA-0810"



@pytest.mark.parametrize("codigo", ["TA-0810A", "TA-0810", "BC35-RCS", "MB128-IM"])
def test_bm25_encuentra_el_codigo_exacto_con_guion(entorno, codigo):
    col, embedder, _ = entorno
    traza = buscar(codigo, DIRECTOR, 1, col, embedder, modo="bm25", tipos=["lista"])
    assert traza.resultados[0].fragmento_id.endswith("#" + codigo)

# --- Ingesta -----------------------------------------------------------------------------------
def test_documento_sin_roles_lo_ve_solo_direccion(tmp_path):
    md = tmp_path / "sin_acl.md"
    md.write_text("---\ntitulo: Sin ACL\n---\n\n# Nota\n\nTexto sin roles declarados.\n")
    meta = fragmentos_documento(md, 500, 50)[0].meta
    assert meta["rol_DIRECCION"] and not meta["rol_OPERADOR_ADMIN"]


def test_fragmentar_respeta_tamano_y_solapa():
    texto = " ".join(f"palabra{i}" for i in range(200))
    piezas = fragmentar(texto, 200, 20)
    assert len(piezas) > 1 and all(len(p) <= 220 for p in piezas)
    assert piezas[0].split()[-1] in piezas[1]  # el final del anterior abre el siguiente


def test_lista_nueva_reemplaza_solo_a_su_proveedor(tmp_path):
    embedder = HashEmbedder()
    col, _ = ingestar(embedder, 500, 50, ruta=tmp_path / "chroma", nombre="test_lista")
    antes_bulonera = len(col.get(where={"proveedor": "bulonera_sur"})["ids"])
    nueva = tmp_path / "herrajes_norte.csv"
    shutil.copy(DATOS / "proveedores" / "herrajes_norte.csv", nueva)
    filas = nueva.read_text(encoding="utf-8").splitlines()[:4]  # encabezado + 3 artículos
    nueva.write_text("\n".join(filas) + "\n", encoding="utf-8")

    assert actualizar_lista(col, embedder, nueva) == 3
    lista = col.get(where={"$and": [{"tipo": "lista"}, {"proveedor": "herrajes_norte"}]})
    assert len(lista["ids"]) == 3
    assert len(col.get(where={"proveedor": "bulonera_sur"})["ids"]) == antes_bulonera


def test_ids_de_fragmentos_unicos(entorno):
    col, _, _ = entorno
    ids = col.get()["ids"]
    assert len(ids) == len(set(ids)) and all(re.match(r"^[\w.-]+#[\w.-]+$", i) for i in ids)
