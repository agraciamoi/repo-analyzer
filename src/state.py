"""
state.py — Definición del estado compartido del grafo LangGraph.

ARQUITECTURA DE TIPOS (dos capas)
─────────────────────────────────
1. MODELOS DE DATOS (Pydantic BaseModel con frozen=True):
   CallInfo, ArgumentInfo, FunctionInfo, ClassInfo, ImportInfo, ModuleInfo.

2. ESTADO DEL GRAFO (TypedDict):
   PipelineState se queda como TypedDict por flexibilidad durante desarrollo.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from pydantic import BaseModel, Field

# ─────────────────────────────────────────────────────────────
# Modelos de datos Pydantic
# ─────────────────────────────────────────────────────────────


class CallInfo(BaseModel, frozen=True):
    """
    Una llamada a función extraída del cuerpo de otra función.

    `callee`:   texto literal del callee (e.g. "self.bar", "os.path.join")
    `resolved`: nombre cualificado resuelto intra-módulo, o "" si no se pudo.

    Nivel B: resuelve self.X(), cls.X(), ClassName.X(), local_func(),
    LocalClass(), incluyendo herencia intra-módulo para self/cls.
    """

    callee: str = Field(
        description="Texto del callee tal como aparece en el código fuente"
    )
    lineno: int = Field(description="Línea del archivo donde ocurre la llamada")
    resolved: str = Field(
        default="",
        description="Nombre cualificado del símbolo resuelto (intra-módulo). "
        "Vacío si no se pudo resolver.",
    )


class ArgumentInfo(BaseModel, frozen=True):
    """Representa un argumento de una función o método."""

    name: str = Field(
        description="Nombre del argumento (e.g. 'user_id', '*args', '**kwargs')"
    )
    annotation: str = Field(
        default="",
        description="Tipo anotado como string (e.g. 'int', 'Optional[str]').",
    )
    default: str = Field(
        default="",
        description="Valor por defecto como string (e.g. '0', 'None', '[]').",
    )


class FunctionInfo(BaseModel, frozen=True):
    """
    Estructura de una función o método extraído por el AST visitor.

    El campo `calls` contiene las llamadas encontradas en el cuerpo,
    con resolución intra-módulo (Nivel B).
    """

    name: str = Field(description="Nombre de la función o método")
    lineno: int = Field(description="Línea donde empieza la definición")
    is_async: bool = Field(default=False, description="True si es `async def`")
    args: list[ArgumentInfo] = Field(
        default_factory=list, description="Lista de argumentos (excluye self/cls)"
    )
    return_annotation: str = Field(
        default="", description="Tipo de retorno como string"
    )
    decorators: list[str] = Field(
        default_factory=list, description="Decoradores como strings"
    )
    docstring: str = Field(default="", description="Docstring de la función")
    calls: list[CallInfo] = Field(
        default_factory=list,
        description="Llamadas a otras funciones encontradas en el cuerpo",
    )


class ClassInfo(BaseModel, frozen=True):
    """Estructura de una clase extraída por el AST visitor."""

    name: str = Field(description="Nombre de la clase")
    lineno: int = Field(description="Línea donde empieza la definición")
    bases: list[str] = Field(
        default_factory=list, description="Clases padre / herencia"
    )
    decorators: list[str] = Field(default_factory=list, description="Decoradores")
    docstring: str = Field(default="", description="Docstring de la clase")
    methods: list[FunctionInfo] = Field(
        default_factory=list, description="Métodos de la clase"
    )


class ImportInfo(BaseModel, frozen=True):
    """
    Representa un import: `import X` o `from X import Y`.

    Se crea UN ImportInfo POR CADA nombre importado para preservar aliases.
    """

    module: str = Field(description="Módulo de origen (e.g. 'os', '.utils')")
    names: list[str] = Field(description="Lo que se importa (e.g. ['path'])")
    alias: str = Field(default="", description="Alias si tiene `as` (e.g. 'np')")


class ModuleInfo(BaseModel, frozen=True):
    """Estructura completa de un archivo .py parseado."""

    filepath: str = Field(description="Ruta relativa al repo")
    docstring: str = Field(default="", description="Docstring del módulo")
    imports: list[ImportInfo] = Field(
        default_factory=list, description="Todos los imports"
    )
    classes: list[ClassInfo] = Field(
        default_factory=list, description="Clases definidas"
    )
    functions: list[FunctionInfo] = Field(
        default_factory=list, description="Funciones top-level"
    )
    loc: int = Field(default=0, description="Líneas de código")


# ─────────────────────────────────────────────────────────────
# Modelos de datos para el análisis LLM
# ─────────────────────────────────────────────────────────────


class ComponentAnalysis(BaseModel, frozen=True):
    """
    Análisis LLM de un componente individual (clase o función).

    El LLM produce uno de estos por cada clase y función top-level
    del módulo. El campo `kind` distingue el tipo para que el
    consumidor sepa cómo interpretar el análisis.
    """

    name: str = Field(description="Nombre del componente")
    kind: str = Field(description="Tipo: 'class' o 'function'")
    purpose: str = Field(
        description="Descripción de qué hace este componente (1-2 frases)"
    )
    patterns: list[str] = Field(
        default_factory=list,
        description="Patrones de diseño detectados (e.g. 'Repository', 'Factory')",
    )


class ModuleAnalysis(BaseModel, frozen=True):
    """
    Análisis LLM completo de un módulo Python.

    Este es el output estructurado que el LLM debe producir para cada
    archivo. Se usa como schema JSON en el parámetro `format` de Ollama,
    lo que fuerza al modelo a devolver JSON válido conforme a esta
    estructura. Pydantic valida el resultado después.

    El enfoque es HÍBRIDO: una sola llamada al LLM por módulo, pero
    pidiendo detalle por componente en el campo `components`.
    """

    filepath: str = Field(description="Ruta relativa del archivo analizado")
    summary: str = Field(description="Resumen general del módulo en 1-2 frases")
    responsibility: str = Field(
        description="Responsabilidad principal del módulo (principio SRP)"
    )
    patterns: list[str] = Field(
        default_factory=list,
        description="Patrones arquitectónicos detectados en el módulo",
    )
    components: list[ComponentAnalysis] = Field(
        default_factory=list,
        description="Análisis individual de cada clase y función top-level",
    )
    key_relationships: list[str] = Field(
        default_factory=list,
        description="Relaciones importantes con otros módulos/componentes",
    )


# ─────────────────────────────────────────────────────────────
# Estado principal del grafo
# ─────────────────────────────────────────────────────────────


class PipelineState(TypedDict, total=False):
    """
    Estado compartido entre todos los nodos del grafo LangGraph.

    Flujo actual:
    clone → parse → knowledge → analyze → report → index → END
    """

    repo_url: str  # Entrada del usuario
    repo_path: str
    modules_analysis: Annotated[list[ModuleInfo], operator.add]
    knowledge_graph: Any  # nx.MultiDiGraph
    modules_llm_analysis: Annotated[list[ModuleAnalysis], operator.add]
    report_path: str
    report_content: str
    index_path: str  # Ruta al directorio de Chroma persistido
    errors: Annotated[list[str], operator.add]
