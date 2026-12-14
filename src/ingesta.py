"""Etapa 1 del RAG: INGESTA. Un solo comando arma todo:

    uv run python src/ingesta.py                          chunking de config.toml
    uv run python src/ingesta.py --tamano 200 --solapamiento 0

1. Carga la exportación del ERP en la base relacional (src/catalogo.py).
2. Lee datos/ y arma fragmentos con metadatos de origen y de permisos:
   - listas de proveedores (datos/proveedores/*.csv): un fragmento por artículo. Solo
     código, descripción y unidad: la columna precio se descarta acá.
   - equivalencias aprobadas (datos/equivalencias_aprobadas.csv): un fragmento por fila.
   - documentos de texto (datos/documentos/*.md): limpieza, secciones markdown y
     fragmentación recursiva con solapamiento. Son los únicos que se fragmentan.
3. Calcula los embeddings y recrea la colección en ChromaDB (sin duplicados al cambiar
   el chunking).

La fragmentación recursiva y la lectura del frontmatter vienen del ejemplo del curso
(03_semana/rag-tiendasur), adaptadas al caso.
"""

import argparse
import csv
import hashlib
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import chromadb

from configuracion import CONFIG, RAIZ

RAG = CONFIG["rag"]
ROLES = list(RAG["roles"])
SEPARADORES = ["\n\n", "\n", ". ", " "]
COLUMNAS_LISTA = ("codigo", "descripcion", "unidad")  # lista blanca: el precio no entra


@dataclass
class Fragmento:
    id: str
    texto: str
    meta: dict


def _hash(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()[:16]


def _metadatos(documento: str, tipo: str, proveedor: str, seccion: str, roles: list[str],
               al_llm: bool = True, **extra) -> dict:
    meta = {"documento": documento, "tipo": tipo, "proveedor": proveedor, "seccion": seccion,
            "roles": ",".join(roles), "al_llm": al_llm, **extra}
    for rol in ROLES:  # un booleano por rol: filtrable con where en Chroma
        meta[f"rol_{rol}"] = rol in roles
    return meta


# --- Listas de proveedores y equivalencias: un fragmento por fila -----------------------
def fragmentos_lista(csv_lista: Path) -> list[Fragmento]:
    proveedor = csv_lista.stem
    documento = f"lista_{proveedor}"
    with open(csv_lista, encoding="utf-8") as f:
        filas = [{c: fila[c].strip() for c in COLUMNAS_LISTA} for fila in csv.DictReader(f)]
    return [
        Fragmento(
            id=f"{documento}#{fila['codigo']}",
            texto=f"{fila['descripcion']} | código {fila['codigo']} | unidad {fila['unidad']}",
            meta=_metadatos(documento, "lista", proveedor, "Lista vigente", ROLES,
                            codigo_proveedor=fila["codigo"], unidad=fila["unidad"],
                            descripcion=fila["descripcion"]),
        )
        for fila in filas
    ]


def fragmentos_equivalencias(csv_equiv: Path) -> list[Fragmento]:
    with open(csv_equiv, encoding="utf-8") as f:
        filas = list(csv.DictReader(f))
    return [
        Fragmento(
            id=f"equivalencias#{e['codigo_erp']}",
            texto=(f"Equivalencia aprobada: el artículo del ERP {e['codigo_erp']} "
                   f"({e['descripcion_erp']}) es {e['codigo_proveedor']} "
                   f"({e['descripcion_proveedor']}) de {e['proveedor']}, unidad {e['unidad']}, "
                   f"factor {e['factor']}. Aprobó {e['aprobado_por']} el {e['fecha']}."),
            meta=_metadatos("equivalencias_aprobadas", "equivalencia", e["proveedor"],
                            "Equivalencias aprobadas", ROLES, codigo_erp=e["codigo_erp"]),
        )
        for e in filas
    ]


# --- Documentos de texto: limpieza, secciones y chunking -------------------------------
def leer_frontmatter(texto: str) -> tuple[dict, str]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", texto, re.S)
    if not m:
        return {}, texto
    meta = {}
    for linea in m.group(1).splitlines():
        if ":" in linea:
            clave, valor = linea.split(":", 1)
            meta[clave.strip()] = valor.strip()
    return meta, texto[m.end():]


def limpiar(texto: str) -> str:
    texto = texto.replace("\r\n", "\n").replace("\t", " ")
    texto = re.sub(r"[^\S\n]+", " ", texto)   # espacios repetidos
    texto = re.sub(r"\n{3,}", "\n\n", texto)   # líneas en blanco repetidas
    return "".join(c for c in texto if c == "\n" or c.isprintable()).strip()


def dividir_secciones(texto: str) -> list[tuple[str, str]]:
    """Corta en los encabezados markdown: (sección, cuerpo). Un fragmento nunca mezcla dos."""
    secciones, buffer, actual = [], [], "General"
    for linea in texto.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)", linea)
        if m:
            if "\n".join(buffer).strip():
                secciones.append((actual, "\n".join(buffer).strip()))
            buffer, actual = [], m.group(2).strip()
        else:
            buffer.append(linea)
    if "\n".join(buffer).strip():
        secciones.append((actual, "\n".join(buffer).strip()))
    return secciones


def _partir(texto: str, tamano: int, separadores: list[str]) -> list[str]:
    if len(texto) <= tamano:
        return [texto]
    sep = next((s for s in separadores if s in texto), None)
    if sep is None:
        return [texto[i:i + tamano] for i in range(0, len(texto), tamano)]
    resto = separadores[separadores.index(sep) + 1:]
    piezas, actual = [], ""
    for parte in texto.split(sep):
        candidato = f"{actual}{sep}{parte}" if actual else parte
        if len(candidato) <= tamano:
            actual = candidato
            continue
        if actual:
            piezas.append(actual)
        if len(parte) > tamano:
            piezas.extend(_partir(parte, tamano, resto))
            actual = ""
        else:
            actual = parte
    if actual:
        piezas.append(actual)
    return piezas


def fragmentar(texto: str, tamano: int, solapamiento: int) -> list[str]:
    """Recursive Character Chunking: párrafo > línea > oración > palabra, con solapamiento."""
    piezas = [p.strip() for p in _partir(texto, tamano, SEPARADORES) if p.strip()]
    salida = []
    for i, pieza in enumerate(piezas):
        if i and solapamiento:
            cola = piezas[i - 1][-solapamiento:]
            cola = cola.split(" ", 1)[1] if " " in cola else cola  # no cortar palabras
            pieza = f"{cola} {pieza}"
        salida.append(pieza)
    return salida


def fragmentos_documento(md: Path, tamano: int, solapamiento: int) -> list[Fragmento]:
    meta, cuerpo = leer_frontmatter(md.read_text(encoding="utf-8"))
    roles = [r.strip() for r in meta.get("roles", "").split(",") if r.strip() in ROLES]
    roles = roles or ["DIRECCION"]  # sin ACL explícita lo ve solo Dirección (deny by default)
    al_llm = meta.get("al_llm", "si").lower() not in ("no", "false")
    documento = md.stem
    texto = limpiar(cuerpo)
    fragmentos = []
    for seccion, contenido in dividir_secciones(texto):
        for pieza in fragmentar(contenido, tamano, solapamiento):
            fragmentos.append(Fragmento(
                id=f"{documento}#{len(fragmentos)}", texto=pieza,
                meta=_metadatos(documento, "documento", meta.get("proveedor", "todos"), seccion,
                                roles, al_llm, titulo=meta.get("titulo", documento),
                                doc_hash=_hash(texto)),
            ))
    return fragmentos


def leer_datos(carpeta: Path, tamano: int, solapamiento: int) -> list[Fragmento]:
    fragmentos = []
    for csv_lista in sorted((carpeta / "proveedores").glob("*.csv")):
        fragmentos += fragmentos_lista(csv_lista)
    equivalencias = carpeta / "equivalencias_aprobadas.csv"
    if equivalencias.exists():
        fragmentos += fragmentos_equivalencias(equivalencias)
    for md in sorted((carpeta / "documentos").glob("*.md")):
        fragmentos += fragmentos_documento(md, tamano, solapamiento)
    return fragmentos


# --- Carga en ChromaDB -------------------------------------------------------------------
def _completar(fragmentos: list[Fragmento], embedder, tamano: int, solapamiento: int):
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for f in fragmentos:
        f.meta.update(hash=_hash(f.texto), chunk_tamano=tamano, chunk_solapamiento=solapamiento,
                      embedding_modelo=embedder.nombre, ingestado_en=ahora)


def _subir(col, fragmentos: list[Fragmento], vectores: list[list[float]]):
    for i in range(0, len(fragmentos), 256):
        lote = fragmentos[i:i + 256]
        col.upsert(ids=[f.id for f in lote], documents=[f.texto for f in lote],
                   metadatas=[f.meta for f in lote], embeddings=vectores[i:i + 256])


def ingestar(embedder, tamano: int | None = None, solapamiento: int | None = None,
             ruta: str | Path | None = None, nombre: str | None = None,
             carpeta: Path | None = None):
    """Recrea la colección. Devuelve (coleccion, reporte)."""
    tamano = tamano if tamano is not None else RAG["chunking"]["tamano"]
    solapamiento = solapamiento if solapamiento is not None else RAG["chunking"]["solapamiento"]
    ruta = ruta or RAIZ / RAG["ruta_chroma"]
    nombre = nombre or RAG["coleccion"]
    carpeta = carpeta or RAIZ / RAG["carpeta_datos"]

    fragmentos = leer_datos(carpeta, tamano, solapamiento)
    _completar(fragmentos, embedder, tamano, solapamiento)

    inicio = time.perf_counter()
    vectores = embedder.embed_documentos([f.texto for f in fragmentos])
    segundos_embedding = time.perf_counter() - inicio

    cliente = chromadb.PersistentClient(path=str(ruta))
    if nombre in [c.name for c in cliente.list_collections()]:
        cliente.delete_collection(nombre)
    col = cliente.create_collection(
        nombre, embedding_function=None,  # los vectores los calcula src/embeddings.py
        metadata={"hnsw:space": "cosine", "embedding_modelo": embedder.nombre})
    _subir(col, fragmentos, vectores)

    por_documento: dict[str, dict] = {}
    for f in fragmentos:
        d = por_documento.setdefault(f.meta["documento"], {
            "documento": f.meta["documento"], "tipo": f.meta["tipo"],
            "proveedor": f.meta["proveedor"], "roles": f.meta["roles"],
            "al_llm": f.meta["al_llm"], "fragmentos": 0})
        d["fragmentos"] += 1
        if d["proveedor"] != f.meta["proveedor"]:
            d["proveedor"] = "varios"
    reporte = {"documentos": list(por_documento.values()), "total": col.count(),
               "tamano": tamano, "solapamiento": solapamiento, "embedding": embedder.nombre,
               "dim": len(vectores[0]) if vectores else 0,
               "segundos_embedding": round(segundos_embedding, 2), "ejemplos": fragmentos}
    return col, reporte


def actualizar_lista(col, embedder, csv_lista: Path) -> int:
    """Llega una lista nueva de UN proveedor: reemplaza solo sus filas en el índice."""
    proveedor = csv_lista.stem
    col.delete(where={"$and": [{"tipo": "lista"}, {"proveedor": proveedor}]})
    fragmentos = fragmentos_lista(csv_lista)
    _completar(fragmentos, embedder, 0, 0)
    _subir(col, fragmentos, embedder.embed_documentos([f.texto for f in fragmentos]))
    return len(fragmentos)


def abrir_coleccion(ruta: str | Path | None = None, nombre: str | None = None):
    cliente = chromadb.PersistentClient(path=str(ruta or RAIZ / RAG["ruta_chroma"]))
    return cliente.get_collection(nombre or RAG["coleccion"], embedding_function=None)


# --- Un solo comando ---------------------------------------------------------------------
def _reporte_markdown(rep: dict, n_erp: int) -> str:
    lineas = [
        f"# Ingesta · chunking {rep['tamano']} caracteres, solapamiento {rep['solapamiento']}",
        "",
        f"- Catálogo del ERP cargado en la base relacional: **{n_erp} artículos** "
        "(sin precio en ninguna consulta).",
        f"- Fragmentos en ChromaDB: **{rep['total']}** · embeddings `{rep['embedding']}` "
        f"({rep['dim']} dimensiones, {rep['segundos_embedding']} s, locales).",
        "",
        "| Documento | Tipo | Proveedor | Roles | ¿Va al LLM? | Fragmentos |",
        "|---|---|---|---|---|---|",
    ]
    for d in rep["documentos"]:
        lineas.append(f"| {d['documento']} | {d['tipo']} | {d['proveedor']} | {d['roles']} | "
                      f"{'sí' if d['al_llm'] else '**no**'} | {d['fragmentos']} |")
    lineas += ["", "## Metadatos de ejemplo", ""]
    # Uno de cada clase: fila de lista, equivalencia, documento común y documento confidencial.
    clases = {}
    for f in rep["ejemplos"]:
        clases.setdefault((f.meta["tipo"], f.meta["al_llm"]), f)
    for f in clases.values():
        lineas += [f"**{f.id}** (`{f.meta['tipo']}`)", "", "```", f.texto[:300], "```", "",
                   "```", *(f"{k}: {v}" for k, v in f.meta.items()), "```", ""]
    return "\n".join(lineas)


if __name__ == "__main__":
    import catalogo
    from embeddings import EmbedderLocal

    parser = argparse.ArgumentParser(description="Ingesta del RAG (un solo comando)")
    parser.add_argument("--tamano", type=int, default=RAG["chunking"]["tamano"])
    parser.add_argument("--solapamiento", type=int, default=RAG["chunking"]["solapamiento"])
    args = parser.parse_args()

    carpeta = RAIZ / RAG["carpeta_datos"]
    n_erp = catalogo.cargar(carpeta / "erp" / "catalogo_erp.csv")
    _, rep = ingestar(EmbedderLocal(), args.tamano, args.solapamiento)
    texto = _reporte_markdown(rep, n_erp)
    salida = RAIZ / "resultados" / "ingesta.md"
    salida.write_text(texto + "\n", encoding="utf-8")
    print(texto)
    print(f"\nGuardado en {salida.relative_to(RAIZ)}")
