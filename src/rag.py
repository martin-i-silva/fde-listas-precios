"""Etapa 3 del RAG: GENERACIÓN con el motor de la PE2.

    responder({"usuario": "admin.operadora", "codigo_erp": "230118"})

1. Usuario -> rol. Sin rol no hay búsqueda.
2. El artículo sale del catálogo del ERP (base relacional): descripción y proveedor.
3. Candidatos: búsqueda híbrida en la lista de ESE proveedor, filtrada por rol. Si una fila
   tiene el mismo código que el ERP, entra primero (la resuelve la regla, sin IA).
4. Contexto: la equivalencia aprobada de ese artículo, si existe, más un cupo de fragmentos
   de las condiciones de su proveedor y otro de los criterios generales. Solo al_llm.
5. Antes de llamar al modelo se revisa el prompt armado: si aparece un fragmento que el rol
   no puede ver, o uno que nunca va al modelo, se corta.
6. El motor de la PE2 valida la salida, que ahora exige fuentes recuperadas.
7. requiere_humano = true si la sugerencia no es segura o si no se pudo generar.
"""

import json
import time

from pydantic import BaseModel, ConfigDict, Field, ValidationError

import catalogo
from configuracion import CONFIG
from contratos import PATRON_CODIGO_ERP, EstadoCruce
from motor import describir_errores, procesar
from recuperacion import buscar, filtro, rol_de

RAG = CONFIG["rag"]
PROMPT_RAG = {"archivo": RAG["prompt"], "version": RAG["version_prompt"]}


class Consulta(BaseModel):
    """Lo que pide el panel: quién consulta y qué artículo del ERP quiere mapear."""

    model_config = ConfigDict(extra="forbid")

    usuario: str = Field(min_length=3, max_length=60)
    codigo_erp: str = Field(pattern=PATRON_CODIGO_ERP)


class FugaDeDatos(RuntimeError):
    """Un fragmento prohibido llegó al prompt. Con el filtro previo no debería pasar nunca."""


def verificar_aislamiento(texto_prompt: str, col, rol: str) -> list[str]:
    """Fragmentos que el rol no puede ver, o que nunca van al modelo, presentes en el prompt."""
    prohibidos = col.get(where={"$or": [{f"rol_{rol}": False}, {"al_llm": False}]},
                         include=["documents"])
    return [fid for fid, texto in zip(prohibidos["ids"], prohibidos["documents"])
            if fid in texto_prompt or texto[:80] in texto_prompt]


def _exactos(col, rol: str, condicion: dict, tipo: str, proveedores: list[str]) -> list[dict]:
    """Búsqueda por igualdad (sin embeddings), con el mismo filtro de rol."""
    base = filtro(rol, proveedores, [tipo], solo_llm=True)
    r = col.get(where={"$and": [*base["$and"], condicion]}, include=["documents", "metadatas"])
    return [{"id": i, "texto": t, "meta": m}
            for i, t, m in zip(r["ids"], r["documents"], r["metadatas"])]


def recuperar(articulo: dict, usuario: str, col, embedder) -> tuple[list, list, dict]:
    rol = rol_de(usuario)
    proveedor = articulo["proveedor"]
    inicio = time.perf_counter()

    # Candidatos: primero la fila con el mismo código (si hay), después la búsqueda híbrida.
    candidatos = _exactos(col, rol, {"codigo_proveedor": articulo["codigo_erp"]}, "lista",
                          [proveedor])
    traza_candidatos = buscar(articulo["descripcion"], usuario, RAG["k_candidatos"], col,
                              embedder, proveedores=[proveedor], tipos=["lista"], solo_llm=True)
    candidatos += [{"id": r.fragmento_id, "texto": r.texto, "meta": r.metadatos}
                   for r in traza_candidatos.resultados]

    # Contexto, con un cupo por tipo de evidencia (ver README, "Iteración del contexto"):
    # la equivalencia aprobada de ESTE artículo, si existe, y los fragmentos más parecidos
    # de las condiciones de su proveedor y de los criterios generales. Con un solo top-k
    # mezclado, equivalencias de otros artículos desplazaban al criterio que hacía falta.
    contexto = _exactos(col, rol, {"codigo_erp": articulo["codigo_erp"]}, "equivalencia",
                        [proveedor])
    filtros_contexto = []
    for alcance in ([proveedor], ["todos"]):
        traza = buscar(articulo["descripcion"], usuario, RAG["k_contexto"], col, embedder,
                       proveedores=alcance, tipos=["documento"], solo_llm=True)
        filtros_contexto.append(traza.filtro)
        contexto += [{"id": r.fragmento_id, "texto": r.texto, "meta": r.metadatos}
                     for r in traza.resultados]

    def sin_repetir(items):
        vistos = set()
        return [i for i in items if not (i["id"] in vistos or vistos.add(i["id"]))]

    candidatos = sin_repetir(candidatos)[:10]  # el contrato admite hasta 10
    contexto = sin_repetir(contexto)[:6]
    info = {"rol": rol, "filtro_candidatos": traza_candidatos.filtro,
            "filtros_contexto": filtros_contexto,
            "candidatos": [c["id"] for c in candidatos], "contexto": [c["id"] for c in contexto],
            "latencia_recuperacion_ms": int((time.perf_counter() - inicio) * 1000)}
    return candidatos, contexto, info


def armar_entrada(articulo: dict, candidatos: list, contexto: list) -> dict:
    """La Entrada de la PE2, ahora armada por el RAG."""
    return {
        "codigo_erp": articulo["codigo_erp"],
        "descripcion_erp": articulo["descripcion"],
        "candidatos": [{"codigo_proveedor": c["meta"]["codigo_proveedor"],
                        "descripcion": c["meta"]["descripcion"],
                        "unidad": c["meta"]["unidad"], "fragmento_id": c["id"]}
                       for c in candidatos],
        "contexto": [{"fragmento_id": c["id"], "documento": c["meta"]["documento"],
                      "texto": c["texto"]} for c in contexto],
    }


def _sin_resultado(consulta: dict, etapa: str, problema: str, **extra) -> dict:
    return {"ok": False, "etapa": etapa, "requiere_humano": True, "salida": None,
            "fuentes": [], "errores": [{"campo": "consulta", "problema": problema}],
            "usuario": consulta.get("usuario"), "codigo_erp": consulta.get("codigo_erp"),
            "intentos": 0, "tokens_entrada": 0, "tokens_salida": 0, "costo_usd": 0.0, **extra}


def responder(consulta: dict, col, embedder, proveedor_llm: str | None = None,
              llamar=None, db=None) -> dict:
    """Contrato PE3: consulta -> recuperar según rol -> Salida con fuentes o requiere_humano.

    llamar: modelo simulado para las pruebas (ver src/modelo_simulado.py).
    """
    try:
        consulta = Consulta(**consulta).model_dump()
    except ValidationError as error:
        return _sin_resultado(consulta, "VALIDACION_ENTRADA",
                              json.dumps(describir_errores(error), ensure_ascii=False))
    try:
        rol = rol_de(consulta["usuario"])
    except PermissionError as error:
        return _sin_resultado(consulta, "SIN_PERMISO", str(error))

    articulo = catalogo.articulo(consulta["codigo_erp"], db)
    if articulo is None:
        return _sin_resultado(consulta, "ARTICULO_INEXISTENTE",
                              f"el código {consulta['codigo_erp']} no está en el catálogo del ERP")

    candidatos, contexto, info = recuperar(articulo, consulta["usuario"], col, embedder)
    extra = {"rol": rol, "proveedor_lista": articulo["proveedor"], "recuperacion": info}
    if not candidatos:
        return _sin_resultado(consulta, "SIN_EVIDENCIA",
                              "no hay filas de la lista del proveedor visibles para este rol",
                              **extra)

    entrada = armar_entrada(articulo, candidatos, contexto)
    fugas = verificar_aislamiento(json.dumps(entrada, ensure_ascii=False), col, rol)
    if fugas:  # defensa en profundidad: nunca debería pasar con el filtro previo
        raise FugaDeDatos(f"fragmentos prohibidos para {rol} en el prompt: {fugas}")

    resultado = procesar(entrada, proveedor_llm, llamar, prompt=PROMPT_RAG)
    salida = resultado.get("salida")
    seguro = bool(resultado["ok"] and salida and
                  salida["estado_cruce"] in (EstadoCruce.EXACTO.value,
                                             EstadoCruce.SUGERIDO_IA.value))
    por_id = {c["id"]: c["meta"] for c in candidatos + contexto}
    fuentes = [{"fragmento_id": f, "documento": por_id[f]["documento"],
                "seccion": por_id[f]["seccion"]}
               for f in (salida or {}).get("fuentes", []) if f in por_id]
    return {**resultado, "usuario": consulta["usuario"], "codigo_erp": consulta["codigo_erp"],
            "descripcion_erp": articulo["descripcion"], "requiere_humano": not seguro,
            "fuentes": fuentes, **extra}
