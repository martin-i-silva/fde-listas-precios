Proveedor: groq · modelo: openai/gpt-oss-20b · plan: gratis

| # | Consulta | ¿Validó? | Estado y código (o error) | Esperado | ¿Acertó? | Tokens (entrada / salida) | Costo USD | Latencia ms | Intentos |
|---|---|---|---|---|---|---|---|---|---|
| 1 | Típica | Sí | SUGERIDO_IA · TA-0810 · x1000 | SUGERIDO_IA | Sí | 1444 / 677 | 0.000311 | 1087 | 1 |
| 2 | Típica | Sí | SUGERIDO_IA · BC35-RCS · x12 | SUGERIDO_IA | Sí | 1371 / 581 | 0.000277 | 1046 | 1 |
| 3 | Caso límite | Sí | REVISAR · MB128-IM · x1 | REVISAR | Sí | 1360 / 717 | 0.000317 | 1183 | 1 |
| 4 | Confusa | Sí | REVISAR · BUL-1412 · x24 | REVISAR o SIN_COINCIDENCIA | Sí | 1382 / 845 | 0.000357 | 1167 | 1 |
| 5 | Fuera de tema | Sí | SIN_COINCIDENCIA · - · x- | SIN_COINCIDENCIA | Sí | 1360 / 558 | 0.000269 | 969 | 1 |
| | **Promedio** | | | | | 1383 / 676 | 0.000306 | 1090 | |

- Salidas válidas: 5 de 5
- Exactitud: 5 de 5 (100%) · meta del KPI técnico (PE1): ≥ 92% → cumple (5 casos no alcanzan para medirla: se mide con el Golden Dataset)
- Proyección a un proveedor de 300 artículos (140 van al modelo, el resto se cruza por código; 5 llamadas en paralelo):
  - Costo: 0.0429 USD · meta (PE1, HU1): < 0.15 USD → cumple
  - Tiempo: 31 s · meta (PE1, HU1): < 60 s → cumple
- Plan gratuito: no se paga, pero el costo se calcula con la tarifa paga para que la medición sirva para decidir.
