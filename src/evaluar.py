"""Golden set (datos/golden_set.json) x 2 configuraciones de chunking x 3 modos de búsqueda.

    uv run python src/evaluar.py              solo recuperación: sin API key, ~1 minuto
    uv run python src/evaluar.py --con-llm    además corre responder() en las preguntas que
                                              son artículos del ERP (usa Groq)

Recrea la colección en cada configuración (chroma_eval/), así no quedan fragmentos de
una corrida anterior que falseen el Top-k. Guarda las tablas en resultados/.

Evid@k: la evidencia exacta está entre los primeros k fragmentos. Para un artículo, la fila
correcta de la lista del proveedor. Para una pregunta, un fragmento del documento esperado
que contiene el texto clave (si el chunking separó la regla de su excepción, no cuenta).
"""

import argparse
import json
import time

from configuracion import CONFIG, RAIZ
from embeddings import EmbedderLocal
from ingesta import ingestar
from recuperacion import buscar

CONFIGS = [("chicos", 200, 0), ("medianos 10%", 500, 50)]
MODOS = ["vectorial", "bm25", "hibrida"]
KS = [1, 3, 5]


def rango_evidencia(pregunta: dict, resultados) -> int | None:
    """Posición (desde 1) del primer fragmento que es la evidencia esperada."""
    for i, r in enumerate(resultados, start=1):
        if "fragmento_esperado" in pregunta:
            if r.fragmento_id == pregunta["fragmento_esperado"]:
                return i
        elif (r.documento == pregunta["documento_esperado"]
              and pregunta["texto_clave"].lower() in r.texto.lower()):
            return i
    return None


def correr(pregunta: dict, col, embedder, modo: str, usuario: str | None = None, k: int = 10):
    return buscar(pregunta["consulta"], usuario or pregunta["usuario"], k, col, embedder,
                  modo=modo, proveedores=pregunta.get("proveedores"),
                  tipos=pregunta.get("tipos"))


def evaluar(golden: list[dict], embedder) -> tuple[list[dict], dict]:
    filas, detalle = [], {}
    normales = [q for q in golden if q["tipo"] == "normal"]
    restringidas = [q for q in golden if q["tipo"] == "restringido"]
    for nombre, tamano, solapamiento in CONFIGS:
        col, rep = ingestar(embedder, tamano, solapamiento, ruta=RAIZ / "chroma_eval",
                            nombre="eval")
        for modo in MODOS:
            aciertos = {k: 0 for k in KS}
            for q in normales:
                rango = rango_evidencia(q, correr(q, col, embedder, modo).resultados)
                detalle[(nombre, modo, q["id"])] = rango
                for k in KS:
                    aciertos[k] += rango is not None and rango <= k
            seguras = sum(q["documento_prohibido"] not in
                          correr(q, col, embedder, modo).documentos_vistos()
                          for q in restringidas)
            filas.append({"Chunking": f"{nombre} ({tamano}c / {solapamiento}c)",
                          "Fragmentos": rep["total"], "Modo": modo,
                          **{f"Evid@{k}": f"{aciertos[k]}/{len(normales)}" for k in KS},
                          "Restringidos sin fuga": f"{seguras}/{len(restringidas)}"})
    return filas, detalle


def tabla(filas: list[dict]) -> str:
    columnas = list(filas[0])
    lineas = ["| " + " | ".join(columnas) + " |", "|" + "---|" * len(columnas)]
    lineas += ["| " + " | ".join(str(f[c]) for c in columnas) + " |" for f in filas]
    return "\n".join(lineas)


def informe_recuperacion(golden, embedder) -> str:
    filas, detalle = evaluar(golden, embedder)
    partes = ["# Golden set y Top-k", "", tabla(filas), ""]

    # Detalle por pregunta: dónde quedó la evidencia en cada modo.
    partes += ["## Posición de la evidencia por pregunta (1 = primera; — = fuera del top 10)",
               ""]
    filas_det = []
    for q in golden:
        if q["tipo"] != "normal":
            continue
        fila = {"#": q["id"], "Consulta": q["consulta"][:60]}
        for nombre, _, _ in CONFIGS:
            for modo in MODOS:
                rango = detalle[(nombre, modo, q["id"])]
                fila[f"{nombre} · {modo}"] = rango if rango else "—"
        filas_det.append(fila)
    partes += [tabla(filas_det), ""]

    # Restringidas: el mismo texto con Dirección (lo ve) y con el operador (no lo ve).
    nombre, tamano, solapamiento = CONFIGS[1]
    col, _ = ingestar(embedder, tamano, solapamiento, ruta=RAIZ / "chroma_eval", nombre="eval")
    partes += ["## Preguntas restringidas: mismo texto, distinto rol", ""]
    filas_r = []
    for q in golden:
        if q["tipo"] != "restringido":
            continue
        for usuario in (q["usuario"], "socio.director"):
            traza = correr(q, col, embedder, "hibrida", usuario=usuario, k=3)
            filas_r.append({"#": q["id"], "Usuario": usuario, "Rol": traza.rol,
                            "Fragmentos visibles": traza.visibles,
                            "Top 3": ", ".join(r.fragmento_id for r in traza.resultados),
                            "¿Aparece el prohibido?":
                                "sí" if q["documento_prohibido"] in traza.documentos_vistos()
                                else "no"})
    partes += [tabla(filas_r), "",
               "Dirección ve el documento en buscar(), pero está marcado `al_llm: no`: "
               "responder() nunca lo manda al modelo, para ningún rol.", ""]

    partes += ["## Preguntas sin respuesta (top 1 de la búsqueda híbrida)", ""]
    for q in golden:
        if q["tipo"] == "sin_respuesta":
            r = correr(q, col, embedder, "hibrida", k=1).resultados
            partes.append(f"- #{q['id']} {q['consulta']} → `{r[0].fragmento_id if r else '-'}` "
                          f"({q['nota']}). La búsqueda siempre devuelve algo: decidir que no hay "
                          "respuesta le toca a la generación.")
    return "\n".join(partes) + "\n"


def informe_llm(golden, embedder) -> str:
    from ingesta import abrir_coleccion
    from rag import responder

    col = abrir_coleccion()
    pausa = CONFIG["medicion"]["pausa_entre_consultas_s"]
    filas = []
    preguntas = [q for q in golden if "codigo_erp" in q]
    for q in preguntas:
        r = responder({"usuario": q["usuario"], "codigo_erp": q["codigo_erp"]}, col, embedder)
        salida = r.get("salida") or {}
        estado = salida.get("estado_cruce", r["etapa"])
        filas.append({"#": q["id"], "Artículo": f"{q['codigo_erp']} {r.get('descripcion_erp', '')[:40]}",
                      "Estado": estado, "Código": salida.get("codigo_proveedor_sugerido") or "—",
                      "Esperado": " o ".join(q["estado_esperado"]),
                      "¿Acertó?": "sí" if estado in q["estado_esperado"] else "no",
                      "requiere_humano": r["requiere_humano"],
                      "Fuentes": ", ".join(f["fragmento_id"] for f in r["fuentes"]) or "—",
                      "Campo que falló": ", ".join(sorted({e["campo"] for e in r.get("errores") or []})) or "—",
                      "Intentos": r["intentos"],
                      "Tokens": f"{r['tokens_entrada']}/{r['tokens_salida']}",
                      "ms": r.get("latencia_ms", 0)})
        print(f"  #{q['id']} {estado}")
        if r.get("ruta") == "LLM" and q is not preguntas[-1]:
            time.sleep(pausa)  # límite por minuto del plan gratuito (ver PE2)
    return "# Golden set de punta a punta (responder)\n\n" + tabla(filas) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--con-llm", action="store_true", help="corre también responder()")
    args = parser.parse_args()

    golden = json.loads((RAIZ / "datos" / "golden_set.json").read_text(encoding="utf-8"))
    embedder = EmbedderLocal()
    texto = informe_recuperacion(golden, embedder)
    (RAIZ / "resultados" / "topk.md").write_text(texto, encoding="utf-8")
    print(texto)
    if args.con_llm:
        texto = informe_llm(golden, embedder)
        (RAIZ / "resultados" / "golden_llm.md").write_text(texto, encoding="utf-8")
        print(texto)
