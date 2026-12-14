# Golden set y Top-k

| Chunking | Fragmentos | Modo | Evid@1 | Evid@3 | Evid@5 | Restringidos sin fuga |
|---|---|---|---|---|---|---|
| chicos (200c / 0c) | 98 | vectorial | 2/6 | 4/6 | 4/6 | 2/2 |
| chicos (200c / 0c) | 98 | bm25 | 4/6 | 4/6 | 5/6 | 2/2 |
| chicos (200c / 0c) | 98 | hibrida | 3/6 | 5/6 | 5/6 | 2/2 |
| medianos 10% (500c / 50c) | 85 | vectorial | 2/6 | 5/6 | 5/6 | 2/2 |
| medianos 10% (500c / 50c) | 85 | bm25 | 5/6 | 6/6 | 6/6 | 2/2 |
| medianos 10% (500c / 50c) | 85 | hibrida | 5/6 | 6/6 | 6/6 | 2/2 |

## Posición de la evidencia por pregunta (1 = primera; — = fuera del top 10)

| # | Consulta | chicos · vectorial | chicos · bm25 | chicos · hibrida | medianos 10% · vectorial | medianos 10% · bm25 | medianos 10% · hibrida |
|---|---|---|---|---|---|---|---|
| 1 | TORNILLO AUTOPERFORANTE 8 X 1 PUNTA MECHA CABEZA FIJADORA ZI | 3 | 1 | 1 | 3 | 1 | 1 |
| 2 | TORNILLO AUTOPERFORANTE 10 X 1 1/2 PUNTA MECHA CABEZA FIJADO | 3 | 1 | 1 | 3 | 1 | 1 |
| 3 | BISAGRA CAZOLETA 35 MM RECTA CON CIERRE SUAVE | 8 | 1 | 3 | 8 | 1 | 3 |
| 4 | CORREDERA TELESCOPICA 450 MM | 1 | 1 | 1 | 1 | 1 | 1 |
| 5 | ¿Cómo se cargan en el ERP los precios de las bisagras cazole | 1 | 5 | 2 | 1 | 1 | 1 |
| 6 | ¿Se puede elegir por descarte entre una manija maciza y una  | 6 | 7 | 6 | 2 | 2 | 1 |

## Preguntas restringidas: mismo texto, distinto rol

| # | Usuario | Rol | Fragmentos visibles | Top 3 | ¿Aparece el prohibido? |
|---|---|---|---|---|---|
| 9 | admin.operadora | OPERADOR_ADMIN | 80 | lista_metalurgica_oeste#PS-01, equivalencias#230110, lista_bulonera_sur#AR-14 | no |
| 9 | socio.director | DIRECCION | 85 | bonificaciones_negociadas#4, lista_metalurgica_oeste#PS-01, lista_bulonera_sur#AR-14 | sí |
| 10 | admin.suplente | OPERADOR_ADMIN | 80 | equivalencias#240300, condiciones_herrajes_norte#2, criterios_equivalencia#2 | no |
| 10 | socio.director | DIRECCION | 85 | bonificaciones_negociadas#2, bonificaciones_negociadas#1, condiciones_herrajes_norte#2 | sí |

Dirección ve el documento en buscar(), pero está marcado `al_llm: no`: responder() nunca lo manda al modelo, para ningún rol.

## Preguntas sin respuesta (top 1 de la búsqueda híbrida)

- #7 TORNILLO AUTOPERFORANTE 14 X 3 PUNTA MECHA CABEZA HEXAGONAL → `lista_bulonera_sur#TA-1410` (discontinuado: no hay fila en la lista vigente). La búsqueda siempre devuelve algo: decidir que no hay respuesta le toca a la generación.
- #8 ¿Cuál es el plazo de pago que da Metalúrgica Oeste? → `bonificaciones_negociadas#1` (ningún documento lo dice). La búsqueda siempre devuelve algo: decidir que no hay respuesta le toca a la generación.
