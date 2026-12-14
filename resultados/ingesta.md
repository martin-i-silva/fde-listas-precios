# Ingesta · chunking 500 caracteres, solapamiento 50

- Catálogo del ERP cargado en la base relacional: **23 artículos** (sin precio en ninguna consulta).
- Fragmentos en ChromaDB: **85** · embeddings `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 dimensiones, 1.92 s, locales).

| Documento | Tipo | Proveedor | Roles | ¿Va al LLM? | Fragmentos |
|---|---|---|---|---|---|
| lista_bulonera_sur | lista | bulonera_sur | DIRECCION,OPERADOR_ADMIN | sí | 24 |
| lista_herrajes_norte | lista | herrajes_norte | DIRECCION,OPERADOR_ADMIN | sí | 20 |
| lista_metalurgica_oeste | lista | metalurgica_oeste | DIRECCION,OPERADOR_ADMIN | sí | 15 |
| equivalencias_aprobadas | equivalencia | varios | DIRECCION,OPERADOR_ADMIN | sí | 4 |
| bonificaciones_negociadas | documento | todos | DIRECCION | **no** | 5 |
| condiciones_bulonera_sur | documento | bulonera_sur | DIRECCION,OPERADOR_ADMIN | sí | 3 |
| condiciones_herrajes_norte | documento | herrajes_norte | DIRECCION,OPERADOR_ADMIN | sí | 6 |
| condiciones_metalurgica_oeste | documento | metalurgica_oeste | DIRECCION,OPERADOR_ADMIN | sí | 2 |
| criterios_equivalencia | documento | todos | DIRECCION,OPERADOR_ADMIN | sí | 6 |

## Metadatos de ejemplo

**lista_bulonera_sur#TA-0834** (`lista`)

```
T.AUTOP. CAB. FIJ. P/MECHA ZINC. 8 x 3/4 | código TA-0834 | unidad MIL
```

```
documento: lista_bulonera_sur
tipo: lista
proveedor: bulonera_sur
seccion: Lista vigente
roles: DIRECCION,OPERADOR_ADMIN
al_llm: True
codigo_proveedor: TA-0834
unidad: MIL
descripcion: T.AUTOP. CAB. FIJ. P/MECHA ZINC. 8 x 3/4
rol_DIRECCION: True
rol_OPERADOR_ADMIN: True
hash: 4f551b774242fed7
chunk_tamano: 500
chunk_solapamiento: 50
embedding_modelo: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
ingestado_en: 2026-12-14T13:58:57+00:00
```

**equivalencias#310245** (`equivalencia`)

```
Equivalencia aprobada: el artículo del ERP 310245 (MANIJA BARRAL 128 MM ACERO INOXIDABLE) es MB128-IM (MANIJA BARRAL INOX 128 MACIZA) de metalurgica_oeste, unidad UNI, factor 1. Aprobó socio.director el 2026-10-02.
```

```
documento: equivalencias_aprobadas
tipo: equivalencia
proveedor: metalurgica_oeste
seccion: Equivalencias aprobadas
roles: DIRECCION,OPERADOR_ADMIN
al_llm: True
codigo_erp: 310245
rol_DIRECCION: True
rol_OPERADOR_ADMIN: True
hash: 59b4e57c09127d97
chunk_tamano: 500
chunk_solapamiento: 50
embedding_modelo: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
ingestado_en: 2026-12-14T13:58:57+00:00
```

**bonificaciones_negociadas#0** (`documento`)

```
Documento confidencial de Dirección. No se comparte con Administración ni con el asistente de IA.
```

```
documento: bonificaciones_negociadas
tipo: documento
proveedor: todos
seccion: Bonificaciones negociadas y costo neto
roles: DIRECCION
al_llm: False
titulo: Bonificaciones negociadas y costo neto (confidencial)
doc_hash: d1d2c84d8080c9b3
rol_DIRECCION: True
rol_OPERADOR_ADMIN: False
hash: 8011c2f0efb0e9d2
chunk_tamano: 500
chunk_solapamiento: 50
embedding_modelo: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
ingestado_en: 2026-12-14T13:58:57+00:00
```

**condiciones_bulonera_sur#0** (`documento`)

```
La lista está en dólares estadounidenses, sin IVA. Se convierte a pesos al tipo de cambio vendedor del Banco Nación del día de la factura.
```

```
documento: condiciones_bulonera_sur
tipo: documento
proveedor: bulonera_sur
seccion: Moneda e impuestos
roles: DIRECCION,OPERADOR_ADMIN
al_llm: True
titulo: Condiciones comerciales de Bulonera Sur (lista 11/2026)
doc_hash: 52162b9df8355d03
rol_DIRECCION: True
rol_OPERADOR_ADMIN: True
hash: 131e430cc449c33e
chunk_tamano: 500
chunk_solapamiento: 50
embedding_modelo: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
ingestado_en: 2026-12-14T13:58:57+00:00
```

