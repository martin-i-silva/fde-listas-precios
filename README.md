# fde-listas-precios · Motor LLM base (Preentrega 2)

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

Esta entrega cubre el núcleo de esa historia: la sugerencia de **una** equivalencia, validada.
La búsqueda de candidatos en el catálogo (RAG), la pantalla de revisión y el Excel quedan para
las próximas entregas: acá los candidatos llegan ya preseleccionados.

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
