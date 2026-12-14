"""Catálogo del ERP en una base relacional (SQLite para el TP; Postgres en producción).

El catálogo no necesita búsqueda semántica: se consulta con WHERE exactos. Se carga una
vez desde la exportación del ERP y responde qué artículos le compra la empresa a cada
proveedor. Así, por cada lista nueva solo se sube la del proveedor.

agru_3 es la marca, que no es lo mismo que el proveedor: una marca puede comprarse a más de
un proveedor. Para el TP la exportación ya trae la columna proveedor; en el cliente hay que
construir esa relación (ver README).

El precio se guarda porque viene en la exportación, pero ninguna consulta de este módulo
lo devuelve: no hay forma de que llegue al índice ni al prompt.
"""

import csv
import sqlite3
from pathlib import Path

from configuracion import CONFIG, RAIZ

COLUMNAS_PUBLICAS = ("codigo_erp", "descripcion", "agru_1", "agru_2", "agru_3", "proveedor")


def ruta_db() -> Path:
    return RAIZ / CONFIG["rag"]["ruta_catalogo_db"]


def cargar(csv_erp: Path, db: Path | None = None) -> int:
    """Recrea la tabla desde la exportación del ERP. Devuelve cuántos artículos cargó."""
    db = db or ruta_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_erp, encoding="utf-8") as f:
        filas = list(csv.DictReader(f))
    with sqlite3.connect(db) as con:
        con.execute("DROP TABLE IF EXISTS articulos")
        con.execute("""CREATE TABLE articulos (
            codigo_erp TEXT PRIMARY KEY, descripcion TEXT NOT NULL,
            agru_1 TEXT, agru_2 TEXT, agru_3 TEXT, proveedor TEXT NOT NULL,
            precio_lista REAL)""")
        con.executemany(
            "INSERT INTO articulos VALUES (:codigo_erp, :descripcion, :agru_1, :agru_2, "
            ":agru_3, :proveedor, :precio_lista)", filas)
    return len(filas)


def _consultar(sql: str, parametros: tuple, db: Path | None) -> list[dict]:
    with sqlite3.connect(db or ruta_db()) as con:
        con.row_factory = sqlite3.Row
        return [dict(fila) for fila in con.execute(sql, parametros)]


_SELECT = f"SELECT {', '.join(COLUMNAS_PUBLICAS)} FROM articulos"  # sin precio_lista


def articulo(codigo_erp: str, db: Path | None = None) -> dict | None:
    filas = _consultar(f"{_SELECT} WHERE codigo_erp = ?", (codigo_erp,), db)
    return filas[0] if filas else None


def articulos_de(proveedor: str, db: Path | None = None) -> list[dict]:
    return _consultar(f"{_SELECT} WHERE proveedor = ? ORDER BY codigo_erp", (proveedor,), db)
