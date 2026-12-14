"""Embeddings locales con fastembed: sin API key, sin costo por consulta y sin que los
textos salgan de la máquina (riesgo 3 de la PE1).

El modelo (~220 MB) se descarga la primera vez y queda en caché. Multilingüe: entiende
español. Interfaz mínima que usan la ingesta y la búsqueda (y el embedder falso de los
tests): nombre, dim, embed_documentos(), embed_consulta().
"""

from configuracion import CONFIG


class EmbedderLocal:
    def __init__(self, modelo: str | None = None):
        from fastembed import TextEmbedding  # import diferido: los tests no lo cargan

        self.nombre = modelo or CONFIG["rag"]["embedding_modelo"]
        self._modelo = TextEmbedding(self.nombre)
        self.dim = len(self.embed_consulta("prueba"))

    def embed_documentos(self, textos: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._modelo.embed(textos)]

    def embed_consulta(self, texto: str) -> list[float]:
        return next(iter(self._modelo.query_embed([texto]))).tolist()
