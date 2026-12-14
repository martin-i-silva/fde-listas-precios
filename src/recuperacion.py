"""Etapa 2 del RAG: RECUPERACIÓN.

    usuario -> rol -> where (filtro ANTES de buscar) -> vectorial || BM25 -> RRF

El mismo where va en las dos búsquedas: un fragmento que el rol no puede ver no entra
ni al cálculo de puntajes. El where también filtra por proveedor y por tipo de fragmento,
así los candidatos de un artículo salen solo de la lista de su proveedor.
"""

import json
import re
import unicodedata
from dataclasses import dataclass, field

from rank_bm25 import BM25Okapi

from configuracion import CONFIG

RAG = CONFIG["rag"]
USUARIOS: dict[str, str] = dict(RAG["usuarios"])
ROLES = list(RAG["roles"])

# Un usuario con un rol que no existe es un error de configuración: falla al importar,
# no en medio de una consulta.
for _usuario, _rol in USUARIOS.items():
    if _rol not in ROLES:
        raise ValueError(f"config.toml: el usuario {_usuario} tiene el rol {_rol}, "
                         f"que no está en [rag.roles] ({', '.join(ROLES)})")

STOPWORDS = set("a al con de del el en la las lo los para por que se sin su un una y o".split())


CODIGO = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")  # TA-0810, BC35-RCS, TA-0810A


def tokenizar(texto: str) -> list[str]:
    """Minúsculas, sin tildes. Conserva medidas como 3/4 o 3.5 en un solo token.

    Un código con guion (TA-0810) suma un token entero además de sus partes: así el
    código exacto le gana a TA-0810A o TP-0810, y "TA 0810" sin guion igual encuentra algo.
    """
    t = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
    partes = [w for w in re.findall(r"\d+(?:[./]\d+)?|[a-z]+", t) if w not in STOPWORDS]
    return partes + CODIGO.findall(t)


def rol_de(usuario: str) -> str:
    if usuario not in USUARIOS:
        raise PermissionError(f"usuario desconocido: {usuario!r}. Sin rol no hay búsqueda.")
    return USUARIOS[usuario]


def filtro(rol: str, proveedores: list[str] | None = None, tipos: list[str] | None = None,
           solo_llm: bool = False) -> dict:
    """El where de Chroma. Siempre empieza por el rol."""
    condiciones = [{f"rol_{rol}": True}]
    if proveedores:
        condiciones.append({"proveedor": {"$in": proveedores}})
    if tipos:
        condiciones.append({"tipo": {"$in": tipos}})
    if solo_llm:
        condiciones.append({"al_llm": True})
    return condiciones[0] if len(condiciones) == 1 else {"$and": condiciones}


@dataclass
class Resultado:
    fragmento_id: str
    documento: str
    texto: str
    puntaje: float
    seccion: str
    metadatos: dict


@dataclass
class Traza:
    usuario: str
    rol: str
    filtro: dict
    visibles: int
    vectorial: list[dict] = field(default_factory=list)
    lexica: list[dict] = field(default_factory=list)
    resultados: list[Resultado] = field(default_factory=list)

    def documentos_vistos(self) -> set[str]:
        """Todo documento que tocó la búsqueda, en cualquiera de las dos listas."""
        return ({r.documento for r in self.resultados}
                | {f["documento"] for f in self.vectorial + self.lexica})


# BM25 se arma sobre lo permitido. Se cachea por filtro y se invalida si cambia el contenido.
_CACHE_BM25: dict = {}


def _permitidos(col, where: dict) -> dict:
    return col.get(where=where, include=["documents", "metadatas"])


def _indice_bm25(col, where: dict):
    permitidos = _permitidos(col, where)
    clave = (col.name, json.dumps(where, sort_keys=True), hash(tuple(permitidos["ids"])),
             hash(tuple(permitidos["documents"])))
    if clave not in _CACHE_BM25:
        corpus = [tokenizar(t) for t in permitidos["documents"]]
        _CACHE_BM25[clave] = (BM25Okapi(corpus) if corpus else None, permitidos)
    return _CACHE_BM25[clave]


def buscar_vectorial(col, embedder, consulta: str, where: dict, k: int) -> list[dict]:
    n = min(k, len(col.get(where=where, include=[])["ids"]))  # Chroma avisa si pedís de más
    if n == 0:
        return []
    r = col.query(query_embeddings=[embedder.embed_consulta(consulta)], n_results=n,
                  where=where, include=["documents", "metadatas", "distances"])
    return [{"rank": i + 1, "id": fid, "documento": m["documento"], "texto": t, "meta": m,
             "similitud": round(1 - d, 4)}
            for i, (fid, m, d, t) in enumerate(zip(r["ids"][0], r["metadatas"][0],
                                                   r["distances"][0], r["documents"][0]))]


def buscar_lexica(col, consulta: str, where: dict, k: int) -> list[dict]:
    bm25, permitidos = _indice_bm25(col, where)
    if bm25 is None:
        return []
    puntajes = bm25.get_scores(tokenizar(consulta))
    orden = sorted(range(len(puntajes)), key=lambda i: puntajes[i], reverse=True)
    orden = [i for i in orden if puntajes[i] > 0][:k]
    return [{"rank": r + 1, "id": permitidos["ids"][i],
             "documento": permitidos["metadatas"][i]["documento"],
             "texto": permitidos["documents"][i], "meta": permitidos["metadatas"][i],
             "bm25": round(float(puntajes[i]), 4)}
            for r, i in enumerate(orden)]


def rrf(*rankings: list[dict], k: int = RAG["rrf_k"]) -> list[dict]:
    """Score_RRF(d) = Σ 1 / (k + rank(d)): fusiona sin normalizar puntajes."""
    tabla: dict[str, dict] = {}
    for ranking in rankings:
        for item in ranking:
            fila = tabla.setdefault(item["id"], {**item, "rrf": 0.0})
            fila["rrf"] += 1 / (k + item["rank"])
    return sorted(tabla.values(), key=lambda f: f["rrf"], reverse=True)


def buscar(consulta: str, usuario: str, k: int, col, embedder, modo: str = "hibrida",
           proveedores: list[str] | None = None, tipos: list[str] | None = None,
           solo_llm: bool = False) -> Traza:
    """Contrato PE3: usuario -> rol -> where en AMBAS búsquedas -> RRF.

    Devuelve una Traza: sus resultados traen documento, fragmento_id, texto y puntaje.
    modo: "hibrida", "vectorial" o "bm25" (los dos últimos, para comparar en evaluar.py).
    """
    modelo_indice = (col.metadata or {}).get("embedding_modelo")
    if modelo_indice and modelo_indice != embedder.nombre:
        raise ValueError(f"el índice se armó con {modelo_indice} y la consulta usa "
                         f"{embedder.nombre}: volvé a correr la ingesta")
    rol = rol_de(usuario)
    where = filtro(rol, proveedores, tipos, solo_llm)
    traza = Traza(usuario=usuario, rol=rol, filtro=where,
                  visibles=len(col.get(where=where, include=[])["ids"]))

    k_previo = max(3 * k, 10)  # cada búsqueda trae más de k antes de fusionar
    if modo in ("hibrida", "vectorial"):
        traza.vectorial = buscar_vectorial(col, embedder, consulta, where, k_previo)
    if modo in ("hibrida", "bm25"):
        traza.lexica = buscar_lexica(col, consulta, where, k_previo)
    fusion = rrf(traza.vectorial, traza.lexica)
    traza.resultados = [
        Resultado(fragmento_id=f["id"], documento=f["documento"], texto=f["texto"],
                  puntaje=round(f["rrf"], 6), seccion=f["meta"]["seccion"], metadatos=f["meta"])
        for f in fusion[:k]
    ]
    return traza
