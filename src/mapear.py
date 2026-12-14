"""El flujo completo de la HU1 para UN proveedor: llega su lista y se mapean sus artículos.

    uv run python src/mapear.py --proveedor herrajes_norte --usuario socio.director
    uv run python src/mapear.py --lista nueva/herrajes_norte.csv ...   reemplaza la lista antes
    uv run python src/mapear.py --codigos 230118 104560 --json         demo: respuesta completa

1. (Opcional) Reemplaza en el índice la lista de ese proveedor, sin tocar las demás.
2. Toma del catálogo del ERP (base relacional) los artículos que se le compran a ese
   proveedor: no se mapea lo que la empresa no vende.
3. Llama a responder() por cada uno y arma la tabla de revisión: lo que requiere_humano
   es lo que Dirección mira primero.
"""

import argparse
import json
import time
from pathlib import Path

import catalogo
from configuracion import CONFIG, RAIZ
from embeddings import EmbedderLocal
from ingesta import abrir_coleccion, actualizar_lista
from rag import responder

PAUSA = CONFIG["medicion"]["pausa_entre_consultas_s"]  # plan gratuito de Groq (ver PE2)


def fila(r: dict) -> str:
    s = r.get("salida") or {}
    estado = s.get("estado_cruce", r["etapa"])
    fuentes = ", ".join(f["fragmento_id"] for f in r["fuentes"]) or "—"
    return (f"| {r['codigo_erp']} | {r.get('descripcion_erp', '')[:45]} | {estado} | "
            f"{s.get('codigo_proveedor_sugerido') or '—'} | {s.get('factor_conversion_um') or '—'} | "
            f"{'**sí**' if r['requiere_humano'] else 'no'} | {fuentes} | {r.get('ruta', '-')} |")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Mapear los artículos de un proveedor")
    parser.add_argument("--proveedor", help="proveedor del catálogo del ERP")
    parser.add_argument("--codigos", nargs="+", help="en vez de un proveedor, estos artículos")
    parser.add_argument("--usuario", default="socio.director")
    parser.add_argument("--lista", type=Path, help="CSV con la lista nueva del proveedor")
    parser.add_argument("--json", action="store_true", help="imprime la respuesta completa")
    args = parser.parse_args()

    col, embedder = abrir_coleccion(), EmbedderLocal()
    if args.lista:
        n = actualizar_lista(col, embedder, args.lista)
        print(f"Lista de {args.lista.stem} reemplazada en el índice: {n} artículos.")

    if args.codigos:
        codigos = args.codigos
    elif args.proveedor:
        codigos = [a["codigo_erp"] for a in catalogo.articulos_de(args.proveedor)]
    else:
        parser.error("indicá --proveedor o --codigos")

    resultados = []
    for i, codigo in enumerate(codigos):
        r = responder({"usuario": args.usuario, "codigo_erp": codigo}, col, embedder)
        resultados.append(r)
        if args.json:
            print(json.dumps({k: v for k, v in r.items()}, ensure_ascii=False, indent=2))
        else:
            print(f"  {codigo}: {(r.get('salida') or {}).get('estado_cruce', r['etapa'])}")
        if r.get("ruta") == "LLM" and i < len(codigos) - 1:
            time.sleep(PAUSA)

    titulo = args.proveedor or "artículos elegidos"
    lineas = [f"# Mapeo: {titulo} · usuario {args.usuario}", "",
              "| Código ERP | Descripción | Estado | Código proveedor | Factor | "
              "¿Revisa Dirección? | Fuentes | Ruta |", "|---|---|---|---|---|---|---|---|",
              *(fila(r) for r in resultados), "",
              f"{sum(r['requiere_humano'] for r in resultados)} de {len(resultados)} van a "
              f"revisión. Tokens: {sum(r['tokens_entrada'] for r in resultados)} de entrada y "
              f"{sum(r['tokens_salida'] for r in resultados)} de salida; costo "
              f"USD {sum(r['costo_usd'] for r in resultados):.5f}."]
    texto = "\n".join(lineas)
    print("\n" + texto)
    if args.proveedor:
        (RAIZ / "resultados" / f"mapeo_{args.proveedor}.md").write_text(texto + "\n",
                                                                        encoding="utf-8")
