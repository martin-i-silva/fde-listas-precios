"""Contrato de datos del mapeo de códigos: qué entra al motor y qué tiene que salir.

Historia de usuario 1 (PE1):
    Como Socio / Director, quiero subir la lista de un proveedor junto con la exportación
    de sus artículos del ERP para que el asistente sugiera las equivalencias
    código proveedor → código ERP, me muestre solo los casos dudosos y genere el Excel
    de carga de códigos, para destrabar el alta de los ~55 proveedores que hoy postergo.

Cada consulta al motor es UN artículo del ERP más una lista corta de candidatos de la
lista del proveedor. En la PE2 los candidatos llegaban preseleccionados. Desde la PE3 los
busca el RAG (src/rag.py), que además agrega fragmentos de contexto y exige fuentes.
"""

from enum import Enum

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from configuracion import CONFIG

UMBRAL_REVISION = CONFIG["reglas"]["umbral_revision"]

PATRON_CODIGO_ERP = r"^\d{4,8}$"
PATRON_CODIGO_PROVEEDOR = r"^[A-Za-z0-9][A-Za-z0-9./-]{1,24}$"


class Unidad(str, Enum):
    """Unidades en que venden los proveedores. El ERP siempre trabaja por unidad."""

    UNI = "UNI"
    DOC = "DOC"  # docena
    DCP = "DCP"  # dos docenas
    MIL = "MIL"  # mil unidades


# Regla determinística: el factor sale de la unidad, no del criterio del modelo.
FACTOR_POR_UNIDAD = {Unidad.UNI: 1, Unidad.DOC: 12, Unidad.DCP: 24, Unidad.MIL: 1000}


class EstadoCruce(str, Enum):
    EXACTO = "EXACTO"  # los códigos coinciden: lo asigna una regla, nunca el modelo
    SUGERIDO_IA = "SUGERIDO_IA"
    REVISAR = "REVISAR"
    SIN_COINCIDENCIA = "SIN_COINCIDENCIA"


# --- Entrada -------------------------------------------------------------------
class Candidato(BaseModel):
    """Una fila de la lista del proveedor. No tiene precio: los precios nunca van al modelo."""

    # Regla de privacidad (riesgo 3 de la PE1): si llega un campo de más, como un precio
    # o una bonificación, la entrada se rechaza antes de llamar a la API.
    model_config = ConfigDict(extra="forbid")

    codigo_proveedor: str = Field(pattern=PATRON_CODIGO_PROVEEDOR)
    descripcion: str = Field(min_length=3, max_length=200)
    unidad: Unidad
    # PE3: el fragmento del índice de donde salió. Lo completa el RAG; en la PE2 no viene.
    fragmento_id: str | None = Field(default=None, max_length=80)


class FragmentoContexto(BaseModel):
    """PE3: un fragmento recuperado (criterio, condición o equivalencia aprobada)."""

    model_config = ConfigDict(extra="forbid")

    fragmento_id: str = Field(max_length=80)
    documento: str = Field(max_length=80)
    texto: str = Field(min_length=1, max_length=2000)


class Entrada(BaseModel):
    """Un artículo del catálogo del ERP y sus candidatos en la lista del proveedor."""

    model_config = ConfigDict(extra="forbid")

    # Regla 1 (patrón): el código interno del ERP es numérico, de 4 a 8 dígitos.
    codigo_erp: str = Field(pattern=PATRON_CODIGO_ERP, description="Código interno del ERP")
    # Regla 2 (largo): sin descripción no hay nada que comparar y no se gastan tokens.
    descripcion_erp: str = Field(min_length=5, max_length=200)
    # Regla 3 (rango): entre 1 y 10 candidatos; más candidatos encarecen cada consulta.
    candidatos: list[Candidato] = Field(min_length=1, max_length=10)
    # PE3: evidencia de apoyo que trae el RAG. Vacía en la PE2.
    contexto: list[FragmentoContexto] = Field(default_factory=list, max_length=6)

    @field_validator("descripcion_erp")
    @classmethod
    def descripcion_legible(cls, valor: str) -> str:
        texto = valor.strip()
        if sum(c.isalpha() for c in texto) < 3:
            raise ValueError("la descripción tiene que tener texto, no solo números o símbolos")
        return texto

    @model_validator(mode="after")
    def candidatos_sin_repetir(self) -> "Entrada":
        codigos = [c.codigo_proveedor for c in self.candidatos]
        if len(codigos) != len(set(codigos)):
            raise ValueError("hay códigos de proveedor repetidos entre los candidatos")
        return self

    def buscar(self, codigo_proveedor: str) -> Candidato | None:
        return next((c for c in self.candidatos if c.codigo_proveedor == codigo_proveedor), None)

    def fragmentos(self) -> set[str]:
        """Los fragmento_id que el modelo puede citar. Vacío en la PE2."""
        ids = {c.fragmento_id for c in self.candidatos if c.fragmento_id}
        return ids | {f.fragmento_id for f in self.contexto}


# --- Salida --------------------------------------------------------------------
class Salida(BaseModel):
    """La equivalencia sugerida para UN artículo del ERP (HU1, criterio 1 de la PE1).

    Las reglas que cruzan campos son field_validator en vez de un model_validator:
    así el error dice exactamente qué campo falló y el reintento se lo muestra al modelo.
    Se valida con contexto: Salida.model_validate_json(texto, context={"entrada": entrada}).
    """

    model_config = ConfigDict(extra="forbid")  # el modelo no puede inventar campos

    codigo_erp: str = Field(pattern=PATRON_CODIGO_ERP, description="El mismo codigo_erp recibido")
    codigo_proveedor_sugerido: str | None = Field(
        description="Código de UNO de los candidatos, copiado tal cual; null si no hay coincidencia",
    )
    factor_conversion_um: int | None = Field(
        description="Unidades del ERP por unidad del proveedor: UNI=1, DOC=12, DCP=24, "
                    "MIL=1000; null si no hay coincidencia",
    )
    # Regla 4 (rango): la confianza va de 0 a 1.
    score_confianza: float = Field(ge=0, le=1)
    # Regla 5 (valores permitidos): solo los cuatro estados de la PE1.
    estado_cruce: EstadoCruce
    motivo: str = Field(min_length=10, max_length=300,
                        description="Por qué, en una o dos oraciones, para quien revisa")
    # PE3 (grounding): los fragmento_id que respaldan la sugerencia.
    fuentes: list[str] = Field(
        default_factory=list, max_length=8,
        description="fragmento_id usados como evidencia, copiados tal cual: siempre el del "
                    "candidato elegido, más los del contexto que hayas usado",
    )

    # PE3: lo decide una regla, no el modelo. Todo lo que no es una sugerencia segura
    # pasa por una persona (HU1, criterio 2).
    @computed_field
    @property
    def requiere_humano(self) -> bool:
        return self.estado_cruce in (EstadoCruce.REVISAR, EstadoCruce.SIN_COINCIDENCIA)

    @field_validator("codigo_erp")
    @classmethod
    def mismo_articulo(cls, valor: str, info: ValidationInfo) -> str:
        entrada = _entrada(info)
        if entrada and valor != entrada.codigo_erp:
            raise ValueError(f"tiene que ser el codigo_erp recibido ({entrada.codigo_erp})")
        return valor

    # Regla 6 (anti-alucinación): el código sugerido tiene que ser uno de los candidatos.
    @field_validator("codigo_proveedor_sugerido")
    @classmethod
    def codigo_existente(cls, valor: str | None, info: ValidationInfo) -> str | None:
        entrada = _entrada(info)
        if entrada and valor is not None and entrada.buscar(valor) is None:
            validos = ", ".join(c.codigo_proveedor for c in entrada.candidatos)
            raise ValueError(f"'{valor}' no está entre los candidatos ({validos}): "
                             "no se inventan códigos")
        return valor

    # Regla 7 (unidades, riesgo 1 de la PE1): el factor tiene que salir de la unidad
    # del candidato elegido. Un MIL leído como UNI es una venta a pérdida.
    @field_validator("factor_conversion_um")
    @classmethod
    def factor_de_la_unidad(cls, valor: int | None, info: ValidationInfo) -> int | None:
        if "codigo_proveedor_sugerido" not in info.data:
            return valor  # el código ya falló: ese error alcanza
        codigo = info.data["codigo_proveedor_sugerido"]
        if codigo is None:
            if valor is not None:
                raise ValueError("sin código sugerido, el factor tiene que ser null")
            return valor
        entrada = _entrada(info)
        if entrada:
            unidad = entrada.buscar(codigo).unidad
            esperado = FACTOR_POR_UNIDAD[unidad]
            if valor != esperado:
                raise ValueError(f"el candidato {codigo} viene en {unidad.value}: "
                                 f"el factor tiene que ser {esperado}")
        elif valor not in FACTOR_POR_UNIDAD.values():
            raise ValueError("el factor tiene que ser 1, 12, 24 o 1000")
        return valor

    # Regla 8 (Human-in-the-Loop, HU1 criterio 2): el estado tiene que ser coherente
    # con el código y con el score.
    @field_validator("estado_cruce")
    @classmethod
    def estado_coherente(cls, valor: EstadoCruce, info: ValidationInfo) -> EstadoCruce:
        if valor == EstadoCruce.EXACTO and (info.context or {}).get("origen") != "regla":
            raise ValueError("EXACTO lo asigna el cruce por código, no el modelo: "
                             "usá SUGERIDO_IA, REVISAR o SIN_COINCIDENCIA")
        if "codigo_proveedor_sugerido" in info.data:
            sin_codigo = info.data["codigo_proveedor_sugerido"] is None
            if valor == EstadoCruce.SIN_COINCIDENCIA and not sin_codigo:
                raise ValueError("SIN_COINCIDENCIA va con codigo_proveedor_sugerido en null")
            if valor != EstadoCruce.SIN_COINCIDENCIA and sin_codigo:
                raise ValueError("sin código sugerido, el estado tiene que ser SIN_COINCIDENCIA")
        score = info.data.get("score_confianza")
        if valor == EstadoCruce.SUGERIDO_IA and score is not None and score < UMBRAL_REVISION:
            raise ValueError(f"con score {score} (menor a {UMBRAL_REVISION}) el estado "
                             "tiene que ser REVISAR: lo decide Dirección")
        return valor


    # Regla 9 (grounding, PE3): solo se citan fragmentos recuperados, y una sugerencia
    # tiene que citar la fila del proveedor que eligió. Sin contexto RAG (PE2) no aplica.
    @field_validator("fuentes")
    @classmethod
    def fuentes_recuperadas(cls, valor: list[str], info: ValidationInfo) -> list[str]:
        entrada = _entrada(info)
        if not entrada or not entrada.fragmentos():
            return valor
        validos = entrada.fragmentos()
        inventados = [f for f in valor if f not in validos]
        if inventados:
            raise ValueError(f"{inventados} no son fragmentos recuperados: citá solo "
                             "fragmento_id que aparezcan en candidatos o contexto")
        codigo = info.data.get("codigo_proveedor_sugerido")
        if codigo:
            candidato = entrada.buscar(codigo)
            if candidato and candidato.fragmento_id and candidato.fragmento_id not in valor:
                raise ValueError(f"falta citar {candidato.fragmento_id}, la fila del "
                                 f"candidato {codigo} que elegiste")
        return valor


def _entrada(info: ValidationInfo) -> Entrada | None:
    return (info.context or {}).get("entrada")
