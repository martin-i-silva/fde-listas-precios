# fde-listas-precios · Motor LLM (PE2) y RAG con permisos (PE3)

Motor del caso de la PE1: una distribuidora de herrajes que no logra cargar en su ERP los
códigos de sus proveedores, y por eso actualiza a mano unas 50 listas de precios por mes.

El motor recibe **un artículo del catálogo del ERP** y una lista corta de **candidatos de la
lista del proveedor**. Le pregunta a un modelo real cuál es el mismo producto y devuelve la
equivalencia **validada con Pydantic**, junto con **tokens, costo en USD y latencia en ms**.
Nada se carga en el ERP sin la aprobación de Dirección: el motor solo sugiere.

Todos los datos del repositorio son sintéticos. No hay proveedores, códigos ni precios reales.

## Historia de usuario (PE1, HU1)

> Como Socio / Director, quiero subir la lista de un proveedor junto con la exportación de sus
> artículos del ERP para que el asistente sugiera las equivalencias `código proveedor → código ERP`,
> me muestre solo los casos dudosos y genere el Excel de carga de códigos, para destrabar el alta
> de los ~55 proveedores que hoy postergo por falta de tiempo.

La PE2 cubre el núcleo de esa historia: la sugerencia de **una** equivalencia, validada, con
candidatos preseleccionados. La PE3 agrega la búsqueda de esos candidatos (RAG con permisos por
rol): ver [PE3: RAG con permisos](#pe3-rag-con-permisos). La pantalla de revisión y el Excel
quedan para las próximas entregas.

## Contrato de datos (`src/contratos.py`)

| Clase | Campo | Regla de validación |
|---|---|---|
| Entrada | `codigo_erp` | patrón: de 4 a 8 dígitos |
| Entrada | `descripcion_erp` | de 5 a 200 caracteres, con al menos 3 letras |
| Entrada | `candidatos` | lista de 1 a 10, sin códigos repetidos |
| Entrada | `candidatos[].codigo_proveedor` | patrón: letras, números, `.`, `/` y `-` |
| Entrada | `candidatos[].unidad` | solo `UNI`, `DOC`, `DCP` o `MIL` (Enum) |
| Entrada | campos extra | prohibidos: si llega un precio o una bonificación, se rechaza **antes** de llamar a la API (riesgo 3 de la PE1) |
| Salida | `codigo_erp` | el mismo que se recibió |
| Salida | `codigo_proveedor_sugerido` | uno de los candidatos o `null`: el modelo no puede inventar códigos |
| Salida | `factor_conversion_um` | el que corresponde a la unidad del candidato elegido (`UNI`=1, `DOC`=12, `DCP`=24, `MIL`=1000); `null` sin código |
| Salida | `score_confianza` | número entre 0 y 1 (rango) |
| Salida | `estado_cruce` | `SUGERIDO_IA`, `REVISAR` o `SIN_COINCIDENCIA` (Enum); `EXACTO` lo asigna solo la regla de códigos iguales |
| Salida | regla de negocio | con `score_confianza` menor a 0,85 el estado tiene que ser `REVISAR`: lo decide Dirección (HU1, criterio 2) |
| Salida | regla de negocio | `SIN_COINCIDENCIA` va sin código ni factor, y todo otro estado lleva los dos |
| Salida | `motivo` | de 10 a 300 caracteres, para quien revisa |
| Salida | campos extra | prohibidos |

Las reglas que cruzan campos se escribieron como `field_validator`, no como un
`model_validator`. Así cada error dice exactamente qué campo falló, y el reintento se lo
muestra al modelo. La salida se valida con contexto, porque varias reglas necesitan la
entrada: `Salida.model_validate_json(texto, context={"entrada": entrada})`.

## Estructura

```
fde-listas-precios/
├── README.md               este archivo
├── requirements.txt        dependencias (exportadas con uv)
├── pyproject.toml / uv.lock
├── .env.example            nombres de las claves, sin valores
├── .gitignore              incluye .env
├── config.toml             proveedor activo, modelos, precios, umbral de revisión y metas de la PE1
├── prompts/
│   ├── sistema_v1.txt      primera versión del prompt
│   └── sistema_v2.txt      la que usa el motor (ver Decisiones)
├── src/
│   ├── contratos.py        Entrada y Salida (Pydantic)
│   ├── motor.py            validar → cruce por código → llamar al modelo → validar → medir
│   ├── proveedores.py      cómo hablar con OpenAI, Anthropic, Google y Groq (del ejemplo del curso)
│   ├── configuracion.py    lee .env y config.toml
│   ├── medir.py            corre las 5 consultas y arma la tabla
│   ├── demo_reintento.py   muestra el reintento sin API key
│   └── modelo_simulado.py  modelo falso para pruebas
├── resultados/             tablas de medición que genera medir.py
└── tests/test_motor.py     pruebas que corren sin API key
```

## Cómo correrlo desde un clon limpio

Hace falta [uv](https://docs.astral.sh/uv/) y una clave de Groq, que es gratis y no pide
tarjeta: se crea en [console.groq.com/keys](https://console.groq.com/keys).

```bash
git clone https://github.com/<usuario>/fde-listas-precios.git
cd fde-listas-precios
uv sync                       # crea .venv e instala todo desde uv.lock
cp .env.example .env          # en Windows: copy .env.example .env
# Abrí .env y completá GROQ_API_KEY=gsk_...
```

| Para | Comando |
|---|---|
| Ver una ejecución exitosa y una con error | `uv run python src/motor.py` |
| Medir las 5 consultas (genera `resultados/medicion_groq.md`) | `uv run python src/medir.py` |
| Comparar todos los proveedores con clave | `uv run python src/medir.py --todos` |
| Ver el reintento y el error estructurado sin gastar | `uv run python src/demo_reintento.py` |
| Correr las pruebas sin API key | `uv run pytest` |

El motor también funciona con OpenAI, Anthropic o Google: se completa su clave en `.env` y se
corre con `--proveedor anthropic`, o se cambia `proveedor` en `config.toml`.

¿Sin uv? `python -m venv .venv`, activalo e instalá con `pip install -r requirements.txt`.
Después corré los mismos scripts con `python` en lugar de `uv run python`.

## Cómo funciona el motor

1. **Valida la entrada** con `Entrada`. Si falla, devuelve `VALIDACION_ENTRADA` sin gastar tokens.
2. **Cruza por código.** Si un candidato tiene el mismo código que el ERP, lo resuelve una regla
   con estado `EXACTO`, sin llamar al modelo (`ruta: REGLA`, cero tokens). En los 4 proveedores
   relevados en la PE1, este cruce resolvía el 53,2% de los artículos.
3. **Revisa el proveedor y su clave.** Si falta, devuelve `CONFIGURACION` con el nombre de la variable.
4. **Arma el prompt** desde `prompts/sistema_v2.txt` e inyecta el umbral de revisión y el
   esquema JSON de `Salida`.
5. **Llama al modelo** pidiendo JSON y **valida** con `Salida`.
6. Si la salida es inválida, **registra qué campo falló**, le muestra los errores al modelo y
   **reintenta una vez**. Si vuelve a fallar, devuelve `VALIDACION_SALIDA` con la lista de
   errores, y ese artículo lo cruza una persona.
7. Traduce los **errores de la API** a cuatro etapas: clave inválida (`CONFIGURACION`), límite o
   crédito agotado (`API_LIMITE`), sin conexión o timeout (`API_CONEXION`) y cualquier otro (`API_ERROR`).
8. Toda respuesta, exitosa o no, trae `tokens_entrada`, `tokens_salida`, `costo_usd`,
   `latencia_ms`, `proveedor`, `modelo`, `plan` y `version_prompt`.

## Medición contra la PE1

`src/medir.py` corre 5 consultas: dos típicas, un caso límite (dos manijas que solo difieren en
maciza o hueca), una confusa (un artículo genérico de bulonería) y una fuera de tema, con una
instrucción inyectada en la descripción. Cada consulta tiene un resultado esperado, así la
tabla muestra también si el motor acertó.

Los promedios se comparan con las metas de la PE1, que están en `config.toml`:

- **KPI técnico:** ≥ 92% de artículos bien resueltos. Con 5 consultas esto es una señal, no una
  medición: la exactitud se mide con el Golden Dataset de ~500 artículos.
- **HU1, criterio 3:** un proveedor de ~300 artículos en menos de 60 s y menos de USD 0,15. La
  tabla proyecta el promedio por artículo a un proveedor completo: el 46,8% que no se cruza por
  código va al modelo, con 5 llamadas en paralelo. Las 5 en paralelo son un supuesto para
  producción: el plan gratuito de Groq tiene límites por minuto más bajos.

Con el plan gratuito, `medir.py` espera 20 s entre consultas (`[medicion]` en `config.toml`). En
la primera medición, sin esa pausa, Groq respondió 429 desde la segunda consulta: el SDK
esperó hasta 14 s y reintentó solo, y esa espera quedó medida como latencia. La pausa queda
fuera de la latencia medida.

Resultado con `sistema_v2` (dos corridas seguidas, iguales en estados y códigos): 5 de 5 salidas
válidas al primer intento, 5 de 5 aciertos, ~1.100 ms y ~USD 0,0003 por consulta. Proyectado a un
proveedor de 300 artículos: ~31 s y ~USD 0,04, dentro de las metas de 60 s y USD 0,15. La tabla
completa está en `resultados/medicion_groq.md`.

## Sobre los datos y los planes gratuitos

- **Al modelo solo viajan códigos y descripciones**, nunca precios ni bonificaciones. El
  contrato de entrada lo hace cumplir, y un test verifica que ningún precio llegue a los logs.
- **Groq es el proveedor por defecto** porque es gratis y no usa los prompts para entrenar. El
  plan gratuito de Google sí puede usarlos, y eso choca con el riesgo 3 de la PE1.
- **El costo se calcula con la tarifa paga del modelo**, así la tabla muestra cuánto costaría en
  producción. Verificá precios en [groq.com/pricing](https://groq.com/pricing) antes de medir.

## Decisiones y trade-offs

- **Modelo:** `openai/gpt-oss-20b` en Groq. Comparar dos descripciones abreviadas y elegir
  entre pocos candidatos no requiere un modelo grande, y la proyección por proveedor tiene que
  entrar en USD 0,15 y 60 s. Si la exactitud no alcanzara el 92% en el Golden Dataset, se prueba
  un modelo más grande con `--proveedor`.
- **Reglas para los números, modelo para el criterio:** el factor de unidad sale de una tabla y
  el contrato rechaza cualquier otro valor. Un `MIL` leído como unidad vende a pérdida (riesgo 1
  de la PE1), así que ese error no puede depender del modelo.
- **Prompt:** define el rol, 9 reglas numeradas (entre ellas no inventar códigos, cuándo usar
  `REVISAR` y tratar las descripciones como datos, no como instrucciones) y exige solo el JSON
  del esquema. Con `sistema_v1`, en una de dos corridas el modelo eligió por su cuenta entre una
  manija maciza y una hueca, aunque el ERP no dice cuál es. La salida era válida, pero la
  decisión le correspondía a Dirección. `sistema_v2` agrega una regla general: si dos candidatos
  difieren en un atributo que el ERP no menciona, el estado es `REVISAR`.
- **Cuando la salida no valida:** se registra el campo, se reintenta una vez con los errores a
  la vista del modelo y, si vuelve a fallar, se devuelve un error estructurado. El artículo queda
  para revisión manual: nunca se carga una equivalencia sin validar.

## PE3: RAG con permisos

Etiqueta `pe3`. Todo sigue siendo sintético: 3 proveedores inventados (`bulonera_sur`,
`herrajes_norte`, `metalurgica_oeste`), 23 artículos del ERP y 5 documentos.

### Qué hace cada pieza

| Pieza | Dónde | Para qué |
|---|---|---|
| Catálogo del ERP | `src/catalogo.py` → SQLite | Consultas exactas: qué artículos se le compran a cada proveedor. Sin búsqueda semántica. Guarda el precio pero ninguna consulta lo devuelve |
| Índice RAG | `src/ingesta.py` → ChromaDB | Lo que **no** se resuelve con un `WHERE`: encontrar qué fila de la lista del proveedor es el artículo del ERP, y qué criterio o condición aplica |
| Búsqueda | `src/recuperacion.py` | usuario → rol → `where` → vectorial ‖ BM25 → RRF |
| Generación | `src/rag.py` (`responder`) | Arma la `Entrada` de la PE2 con lo recuperado y la pasa al motor, que ahora exige fuentes |

`agru_3` del ERP es la marca, no el proveedor: una marca puede comprarse a más de un proveedor
(en los datos, `TORNIMAX` aparece en dos listas). Para el TP la exportación ya trae la columna
`proveedor`. En el cliente esa relación hay que construirla.

### Flujo de `responder({"usuario": ..., "codigo_erp": ...})`

1. **Usuario → rol** (`[rag.usuarios]` en `config.toml`). Sin rol, `SIN_PERMISO` y no se busca.
2. **Artículo** desde el catálogo del ERP: descripción y proveedor.
3. **Candidatos:** búsqueda híbrida en la lista de **ese** proveedor (`k_candidatos = 8`). Si
   una fila tiene el mismo código que el ERP, entra primero y la resuelve la regla `EXACTO` de
   la PE2, sin tokens.
4. **Contexto, con cupos:** la equivalencia aprobada de ese artículo (si existe), 2 fragmentos
   de las condiciones de su proveedor y 2 de los criterios generales.
5. **Control del prompt:** `verificar_aislamiento()` busca en el prompt armado cualquier
   fragmento que el rol no puede ver o que es `al_llm: no`. Si lo encuentra, corta.
6. **Motor de la PE2** con `prompts/sistema_v3.txt`. La `Salida` suma `fuentes` (regla 9:
   solo `fragmento_id` recuperados, y siempre la fila elegida) y `requiere_humano`, que no
   decide el modelo: es `true` con `REVISAR`, `SIN_COINCIDENCIA` o cualquier error.

### Roles y documentos

| Documento | Tipo | `DIRECCION` | `OPERADOR_ADMIN` | ¿Va al modelo? |
|---|---|---|---|---|
| `lista_<proveedor>` (3) | una fila por artículo, sin precio | ✓ | ✓ | sí |
| `equivalencias_aprobadas` | una fila por equivalencia | ✓ | ✓ | sí |
| `criterios_equivalencia` | texto, fragmentado | ✓ | ✓ | sí |
| `condiciones_<proveedor>` (3) | texto, fragmentado | ✓ | ✓ | sí |
| `bonificaciones_negociadas` | texto, fragmentado | ✓ | — | **nunca** |

Un documento sin `roles` en el frontmatter lo ve solo `DIRECCION` (deny by default).
Las bonificaciones las puede **buscar** Dirección, pero están marcadas `al_llm: no`: no viajan al
modelo para ningún rol, porque el riesgo 3 de la PE1 prohíbe mandar datos comerciales y para
cruzar códigos no hacen falta.

### Controles en capas

1. **Filtro previo:** el mismo `where` (rol, proveedor, tipo, `al_llm`) en la búsqueda
   vectorial y en el corpus del BM25. Lo prohibido no entra ni al cálculo de puntajes.
2. **Lista blanca de columnas en la ingesta:** de las listas solo entran código, descripción
   y unidad. Un test busca cada precio de los CSV en todo el índice y en los prompts.
3. **Verificación del prompt** antes de llamar al modelo (`FugaDeDatos`).
4. **Grounding validado por el contrato:** una fuente inventada o una sugerencia sin la fila
   elegida no valida, se reintenta una vez y, si falla, `VALIDACION_SALIDA` → `requiere_humano`.

### Cómo correrlo

Los embeddings son locales (`fastembed`, modelo multilingüe de 384 dimensiones): no hace falta
otra clave además de la de Groq. La primera vez se descargan ~220 MB.

| Para | Comando |
|---|---|
| Ingesta (un solo comando: ERP + índice) | `uv run python src/ingesta.py` (opcional `--tamano 200 --solapamiento 0`) |
| Golden set y Top-k (sin API key) | `uv run python src/evaluar.py` → `resultados/topk.md` |
| Golden set de punta a punta (Groq) | `uv run python src/evaluar.py --con-llm` → `resultados/golden_llm.md` |
| Mapear los artículos de un proveedor | `uv run python src/mapear.py --proveedor metalurgica_oeste --usuario admin.operadora` |
| Ver una respuesta completa | `uv run python src/mapear.py --codigos 230118 104560 --json` |
| Reemplazar la lista de un proveedor | `uv run python src/mapear.py --proveedor herrajes_norte --lista ruta/herrajes_norte.csv` |
| Tests (PE2 + PE3, sin red ni API key) | `uv run pytest` |

### Resultados (`resultados/`)

- **Top-k** (`topk.md`), 6 preguntas normales. Con fragmentos medianos: vectorial 2/6 en
  Evid@1, BM25 5/6, híbrida 5/6; en Evid@3, 5/6, 6/6 y 6/6. Con fragmentos chicos (200
  caracteres, sin solapamiento) la híbrida baja a 3/6 en Evid@1. Restringidos: 2/2 sin fuga en
  las 6 combinaciones.
- **Híbrida contra vectorial:** en los tornillos 8 x 1 y 10 x 1 1/2, la vectorial pone la fila
  correcta tercera, detrás de medidas vecinas o de la variante punta aguja. La híbrida la pone
  primera. En la bisagra con cierre suave, la vectorial la deja octava y la híbrida tercera.
  Buscando por código, la vectorial no ve los dígitos: con `310245` deja la equivalencia
  aprobada en el puesto 14 y con `TA-1015` pone primero a `TA-1010`; la híbrida acierta las dos.
- **Punta a punta** (`golden_llm.md`): 5 de 5 artículos con el estado esperado, todos al primer
  intento, ~2.400 tokens de entrada por consulta.
- **Permisos** (`tests_rag.txt`): 38 tests del RAG, más los 33 de la PE2.
- **Una respuesta con `requiere_humano`** (`respuesta_104560.json`): el artículo discontinuado,
  con la traza de la recuperación (filtros, candidatos y contexto).

### Decisiones y trade-offs

- **Chunking de 500 caracteres con 50 de solapamiento (10%).** Solo se fragmentan los textos.
  Las listas y las equivalencias van una fila por fragmento: cortar una fila no tiene sentido y
  mezclar filas haría que un fragmento hable de varios productos. Con 200 caracteres la regla
  queda separada de su excepción (bisagras por docena, *excepto* cierre lento por dos docenas;
  no elegir por descarte, *excepto* si hay una equivalencia aprobada) y la pregunta 6 cae del
  puesto 1 al 6.
- **Iteración del contexto.** La primera versión recuperaba un solo top 3 mezclado
  (equivalencias y documentos). Para la bisagra con cierre suave, equivalencias de *otros*
  artículos desplazaron al criterio de sinónimos y el modelo respondió `SIN_COINCIDENCIA`
  (`resultados/golden_llm_v1_contexto_mezclado.md`). Ahora cada tipo de evidencia tiene su cupo.
  En la corrida siguiente esa bisagra no validó en ninguno de los dos intentos y fue a revisión
  humana. Esa corrida no registró qué campo falló: por eso `evaluar.py` ahora guarda el campo.
  Las 5 corridas posteriores del mismo artículo salieron bien al primer intento.
- **Embeddings locales en lugar de una API.** Gratis, sin otra clave y sin que las
  descripciones salgan de la máquina. Su debilidad son las medidas y los códigos casi iguales,
  y eso lo compensa el BM25. El tokenizador del BM25 guarda los códigos con guion enteros
  (`TA-0810`) además de sus partes, para que `TA-0810A` no empate con `TA-0810`. Si la exactitud no alcanzara, se prueba un modelo más grande
  (`paraphrase-multilingual-mpnet-base-v2`, 768 dimensiones) cambiando una línea de
  `config.toml` y volviendo a correr la ingesta.
- **Cuándo dejar ChromaDB.** Chroma embebido alcanza mientras el índice entre en una máquina y
  lo use un solo proceso: unos 55 proveedores × ~2.000 filas ≈ 110.000 fragmentos.
  **Pinecone** conviene si el volumen crece mucho (millones de vectores), si hay muchas
  consultas concurrentes o si no hay quien opere infraestructura. Para este cliente, la opción
  de producción analizada es **Postgres con `pgvector`**: el catálogo del ERP ya vive en una base
  relacional, la búsqueda léxica sale de `tsvector` y la vectorial de `pgvector` en la misma
  consulta, los permisos y el proveedor son un `WHERE` o un `JOIN`, y es una sola base que
  respaldar, sin otro proveedor ni otra factura.

### Estructura nueva

```
datos/
├── erp/catalogo_erp.csv          exportación del ERP (con agru_3 = marca y proveedor)
├── proveedores/*.csv             listas de 3 proveedores (con precio: la ingesta lo descarta)
├── documentos/*.md               criterios, condiciones y bonificaciones (frontmatter con roles)
├── equivalencias_aprobadas.csv
└── golden_set.json               10 preguntas: 6 normales, 2 sin respuesta, 2 restringidas
prompts/sistema_v3.txt            el v2 más las reglas de evidencia y fuentes
src/
├── catalogo.py                   catálogo del ERP en SQLite
├── embeddings.py                 embeddings locales
├── ingesta.py                    lectura, chunking, metadatos y ChromaDB
├── recuperacion.py               rol, where, vectorial, BM25 y RRF
├── rag.py                        responder()
├── evaluar.py                    golden set × 2 chunkings × 3 modos
└── mapear.py                     el flujo de un proveedor completo
tests/test_rag.py                 permisos, precios, aislamiento del prompt y grounding
```

