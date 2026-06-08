"""
nodes/knowledge.py — Nodo que construye el grafo de conocimiento con NetworkX.

RESPONSABILIDAD
──────────────
Toma los `ModuleInfo` producidos por el parser y construye un grafo dirigido
(nx.MultiDiGraph) con los nodos y aristas que representan la estructura
del proyecto.

¿POR QUÉ MultiDiGraph Y NO DiGraph?
────────────────────────────────────
Un MultiDiGraph permite múltiples aristas entre los mismos nodos. Esto
es necesario porque:
  - Un módulo puede importar varios nombres del mismo módulo (N aristas IMPORTS)
  - Una función puede llamar a otra función varias veces (N aristas CALLS)
  - Podríamos tener una arista CONTAINS y una CALLS entre los mismos nodos

Con un DiGraph simple solo habría una arista entre cada par, perdiendo
información.

CONVENCIÓN DE IDs
─────────────────
  Módulo:          "module:src/core/models.py"
  Clase:           "class:src/core/models.py::User"
  Función top:     "func:src/core/models.py::standalone_helper"
  Método:          "func:src/core/models.py::User.create_user"
  Externo:         "ext:os.path"  /  "ext:pydantic.BaseModel"

El separador `::` evita colisiones con paths de archivo o nombres Python.
Los nodos "ext:" representan símbolos que no pertenecen al repo (librerías,
stdlib, builtins). Se marcan con `external=True` para poder filtrarlos
en visualizaciones.

TIPOS DE ARISTA
──────────────
  CONTAINS:       Module → Class, Module → Function, Class → Method
  INHERITS_FROM:  Class → Class (puede apuntar a un nodo externo)
  IMPORTS:        Module → Module/ExternalModule (una arista por símbolo)
  CALLS:          Function → Function (solo las resueltas en Nivel B)

DISEÑO DELIBERADO: SOLO CALLS RESUELTAS
────────────────────────────────────────
Solo creamos aristas CALLS para llamadas con `resolved != ""`. Las no
resueltas se pierden en el grafo (pero siguen en ModuleInfo.functions[].calls
para análisis posterior o para cuando implementemos Nivel C).

Esto evita aristas "rotas" que apuntan a strings sin nodo destino.
"""

from __future__ import annotations

import logging
from typing import Any

import networkx as nx

from state import (
    ClassInfo,
    FunctionInfo,
    ModuleInfo,
    PipelineState,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# Helpers para IDs
# ─────────────────────────────────────────────────────────────


def _module_id(filepath: str) -> str:
    return f"module:{filepath}"


def _class_id(filepath: str, class_name: str) -> str:
    return f"class:{filepath}::{class_name}"


def _func_id(filepath: str, func_name: str) -> str:
    """Para funciones top-level."""
    return f"func:{filepath}::{func_name}"


def _method_id(filepath: str, class_name: str, method_name: str) -> str:
    """Para métodos de clase."""
    return f"func:{filepath}::{class_name}.{method_name}"


def _ext_id(name: str) -> str:
    """Para símbolos externos (librerías, stdlib)."""
    return f"ext:{name}"


# ─────────────────────────────────────────────────────────────
# Construcción del grafo
# ─────────────────────────────────────────────────────────────


def _add_module_nodes(
    graph: nx.MultiDiGraph,
    module: ModuleInfo,
) -> None:
    """
    Añade al grafo los nodos de un módulo: el propio módulo, sus clases
    (con métodos), y sus funciones top-level.

    También añade las aristas CONTAINS correspondientes.
    """
    fp = module.filepath
    mod_id = _module_id(fp)

    # ── Nodo del módulo ──
    graph.add_node(
        mod_id,
        kind="module",
        filepath=fp,
        docstring=module.docstring,
        loc=module.loc,
        label=fp,
    )

    # ── Funciones top-level ──
    for func in module.functions:
        fid = _func_id(fp, func.name)
        graph.add_node(
            fid,
            kind="function",
            filepath=fp,
            name=func.name,
            lineno=func.lineno,
            is_async=func.is_async,
            docstring=func.docstring,
            return_annotation=func.return_annotation,
            decorators=func.decorators,
            label=func.name,
        )
        graph.add_edge(mod_id, fid, relation="CONTAINS")

    # ── Clases ──
    for cls in module.classes:
        cid = _class_id(fp, cls.name)
        graph.add_node(
            cid,
            kind="class",
            filepath=fp,
            name=cls.name,
            lineno=cls.lineno,
            bases=cls.bases,
            docstring=cls.docstring,
            decorators=cls.decorators,
            label=cls.name,
        )
        graph.add_edge(mod_id, cid, relation="CONTAINS")

        # ── Métodos ──
        for method in cls.methods:
            mid = _method_id(fp, cls.name, method.name)
            graph.add_node(
                mid,
                kind="method",
                filepath=fp,
                class_name=cls.name,
                name=method.name,
                lineno=method.lineno,
                is_async=method.is_async,
                docstring=method.docstring,
                return_annotation=method.return_annotation,
                decorators=method.decorators,
                label=f"{cls.name}.{method.name}",
            )
            graph.add_edge(cid, mid, relation="CONTAINS")


def _add_inheritance_edges(
    graph: nx.MultiDiGraph,
    module: ModuleInfo,
    class_ids_by_name: dict[str, str],
) -> None:
    """
    Añade aristas INHERITS_FROM.

    Si la base es una clase del repo → arista a ese nodo.
    Si la base es externa → crea un nodo externo stub.

    `class_ids_by_name` mapea nombre simple → ID del nodo, para
    resolver herencia intra-repo. Solo contiene clases del repo.
    """
    fp = module.filepath

    for cls in module.classes:
        cid = _class_id(fp, cls.name)
        for base_name in cls.bases:
            # ¿Es una clase del repo?
            if base_name in class_ids_by_name:
                target = class_ids_by_name[base_name]
            else:
                # Nodo externo stub
                target = _ext_id(base_name)
                if not graph.has_node(target):
                    graph.add_node(
                        target,
                        kind="external",
                        name=base_name,
                        external=True,
                        label=f"[ext] {base_name}",
                    )
            graph.add_edge(cid, target, relation="INHERITS_FROM")


def _add_import_edges(
    graph: nx.MultiDiGraph,
    module: ModuleInfo,
) -> None:
    """
    Añade aristas IMPORTS desde el módulo hacia sus dependencias.

    Cada ImportInfo genera una arista. Los targets que no están en el
    grafo se crean como nodos externos.

    Nota: no intentamos resolver `from .utils import X` a un módulo
    concreto del repo — eso sería Nivel C. Las aristas apuntan al
    string del módulo tal como aparece en el import.
    """
    fp = module.filepath
    mod_id = _module_id(fp)

    for imp in module.imports:
        target = _ext_id(imp.module)
        if not graph.has_node(target):
            graph.add_node(
                target,
                kind="external",
                name=imp.module,
                external=True,
                label=f"[ext] {imp.module}",
            )
        # Una arista por cada nombre importado
        for name in imp.names:
            graph.add_edge(
                mod_id,
                target,
                relation="IMPORTS",
                imported_name=name,
                alias=imp.alias,
            )


def _add_call_edges(
    graph: nx.MultiDiGraph,
    module: ModuleInfo,
) -> None:
    """
    Añade aristas CALLS entre funciones/métodos.

    SOLO procesa llamadas RESUELTAS (resolved != ""). Las no resueltas
    se ignoran — no hay nodo destino confiable.

    El `resolved` tiene la forma "func_name" o "ClassName.method_name".
    Lo mapeamos al ID del nodo correspondiente dentro del mismo módulo.
    """
    fp = module.filepath

    def _process_calls(func: FunctionInfo, caller_id: str) -> None:
        for call in func.calls:
            if not call.resolved:
                continue

            # Determinar el ID del callee
            if "." in call.resolved:
                # ClassName.method_name
                cls_name, meth_name = call.resolved.split(".", 1)
                callee_id = _method_id(fp, cls_name, meth_name)
            else:
                # Puede ser una función top-level o un constructor de clase
                name = call.resolved
                # Verificar si es una clase (constructor) o función
                func_id = _func_id(fp, name)
                class_id_candidate = _class_id(fp, name)
                if graph.has_node(class_id_candidate):
                    callee_id = class_id_candidate
                elif graph.has_node(func_id):
                    callee_id = func_id
                else:
                    continue  # No encontramos el nodo destino

            if graph.has_node(callee_id):
                graph.add_edge(
                    caller_id,
                    callee_id,
                    relation="CALLS",
                    callee_raw=call.callee,
                    lineno=call.lineno,
                )

    # Funciones top-level
    for func in module.functions:
        caller_id = _func_id(fp, func.name)
        _process_calls(func, caller_id)

    # Métodos
    for cls in module.classes:
        for method in cls.methods:
            caller_id = _method_id(fp, cls.name, method.name)
            _process_calls(method, caller_id)


# ─────────────────────────────────────────────────────────────
# Nodo principal
# ─────────────────────────────────────────────────────────────


def build_knowledge_graph(state: PipelineState) -> dict[str, Any]:
    """
    Nodo LangGraph: construye el grafo de conocimiento con NetworkX.

    Lee:    state["modules_analysis"]
    Escribe: state["knowledge_graph"] (nx.MultiDiGraph)

    El orden de construcción importa:
    1. Primero todos los nodos (módulos, clases, funciones, métodos)
       con sus aristas CONTAINS.
    2. Después INHERITS_FROM — necesita saber qué clases existen.
    3. Después IMPORTS — crea nodos externos según necesidad.
    4. Al final CALLS — necesita que todos los nodos existan para
       crear aristas solo hacia nodos reales.
    """
    modules: list[ModuleInfo] = state.get("modules_analysis", [])

    if not modules:
        return {
            "knowledge_graph": nx.MultiDiGraph(),
            "errors": ["[knowledge] No hay módulos para construir el grafo."],
        }

    graph = nx.MultiDiGraph()

    # ── Paso 1: Nodos + CONTAINS ──
    for module in modules:
        _add_module_nodes(graph, module)

    # Construir índice de clases por nombre simple para resolver herencia
    # NOTA: si hay dos clases con el mismo nombre en módulos distintos,
    # la última gana. Esto es una limitación aceptable para Nivel B.
    class_ids_by_name: dict[str, str] = {}
    for module in modules:
        for cls in module.classes:
            class_ids_by_name[cls.name] = _class_id(module.filepath, cls.name)

    # ── Paso 2: INHERITS_FROM ──
    for module in modules:
        _add_inheritance_edges(graph, module, class_ids_by_name)

    # ── Paso 3: IMPORTS ──
    for module in modules:
        _add_import_edges(graph, module)

    # ── Paso 4: CALLS ──
    for module in modules:
        _add_call_edges(graph, module)

    # ── Métricas ──
    n_nodes = graph.number_of_nodes()
    n_edges = graph.number_of_edges()
    internal_nodes = sum(
        1 for _, d in graph.nodes(data=True) if not d.get("external", False)
    )
    external_nodes = n_nodes - internal_nodes

    edge_counts: dict[str, int] = {}
    for _, _, d in graph.edges(data=True):
        rel = d.get("relation", "UNKNOWN")
        edge_counts[rel] = edge_counts.get(rel, 0) + 1

    logger.info(
        f"Grafo construido: {n_nodes} nodos ({internal_nodes} internos, "
        f"{external_nodes} externos), {n_edges} aristas "
        f"({edge_counts})"
    )

    return {
        "knowledge_graph": graph,
        "errors": [],
    }
