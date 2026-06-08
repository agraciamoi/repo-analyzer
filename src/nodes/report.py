"""
nodes/report.py — Nodo que genera un informe Markdown + exporta análisis LLM.

GENERA DOS ARCHIVOS:
───────────────────
1. {repo}_{timestamp}.md  — Informe Markdown completo con:
   - Resumen ejecutivo (métricas)
   - Estructura del proyecto
   - Arquitectura y dependencias (del grafo)
   - Módulos principales (parser + LLM integrado)
   - Análisis semántico LLM (sección dedicada)
   - Jerarquía de clases
   - Errores encontrados

2. {repo}_{timestamp}_llm_analysis.json — Exportación completa del
   análisis LLM en JSON, para consumo programático futuro (RAG,
   búsquedas, dashboards, etc.)

DISEÑO: DETERMINISTA CON ENRIQUECIMIENTO LLM
────────────────────────────────────────────
El informe se genera SIEMPRE, con o sin LLM. Cuando hay análisis
LLM disponible, se añade una sección dedicada y se enriquece el
detalle de cada módulo.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from state import (
    ModuleAnalysis,
    ModuleInfo,
    PipelineState,
)

logger = logging.getLogger(__name__)

REPORTS_DIR = Path(
    os.environ.get(
        "REPORTS_DIR",
        str(Path.home() / ".repo-analyzer" / "reports"),
    )
)


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────


def _build_llm_index(
    analyses: list[ModuleAnalysis],
) -> dict[str, ModuleAnalysis]:
    return {a.filepath: a for a in analyses}


def _format_tree(modules: list[ModuleInfo]) -> str:
    """Genera un árbol visual de archivos."""
    paths = sorted(m.filepath for m in modules)
    loc_map = {m.filepath: m.loc for m in modules}
    lines: list[str] = []
    for path in paths:
        depth = path.count("/") + path.count("\\")
        indent = "    " * depth
        loc = loc_map.get(path, 0)
        loc_str = f" ({loc} LOC)" if loc > 0 else ""
        name = path.split("/")[-1].split("\\")[-1]
        lines.append(f"{indent}{name}{loc_str}")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────
# Secciones del informe
# ─────────────────────────────────────────────────────────────


def _section_header(
    modules: list[ModuleInfo],
    kg: Any | None,
    llm_analyses: list[ModuleAnalysis],
    repo_path: str,
) -> str:
    total_loc = sum(m.loc for m in modules)
    total_classes = sum(len(m.classes) for m in modules)
    total_functions = sum(len(m.functions) for m in modules)
    total_methods = sum(len(cls.methods) for m in modules for cls in m.classes)

    repo_name = Path(repo_path).name if repo_path else "Unknown"
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        f"# Análisis de Repositorio: {repo_name}",
        "",
        f"*Generado automáticamente el {timestamp}*",
        "",
        "## Resumen Ejecutivo",
        "",
        "| Métrica | Valor |",
        "|---------|-------|",
        f"| Archivos Python | {len(modules)} |",
        f"| Líneas de código | {total_loc:,} |",
        f"| Clases | {total_classes} |",
        f"| Funciones top-level | {total_functions} |",
        f"| Métodos | {total_methods} |",
    ]

    if kg is not None:
        n_nodes = kg.number_of_nodes()
        n_edges = kg.number_of_edges()
        internal = sum(1 for _, d in kg.nodes(data=True) if not d.get("external"))
        lines.append(f"| Nodos del grafo | {n_nodes} ({internal} internos) |")
        lines.append(f"| Aristas del grafo | {n_edges} |")

    if llm_analyses:
        lines.append(f"| Módulos analizados (LLM) | {len(llm_analyses)} |")

    lines.append("")
    return "\n".join(lines)


def _section_structure(modules: list[ModuleInfo]) -> str:
    return "\n".join(
        [
            "## Estructura del Proyecto",
            "",
            "```",
            _format_tree(modules),
            "```",
            "",
        ]
    )


def _section_dependencies(kg: Any | None) -> str:
    if kg is None:
        return ""

    lines = ["## Arquitectura y Dependencias", ""]

    edge_counts: dict[str, int] = {}
    for _, _, d in kg.edges(data=True):
        rel = d.get("relation", "?")
        edge_counts[rel] = edge_counts.get(rel, 0) + 1

    lines.append("### Grafo de Conocimiento")
    lines.append("")
    lines.append("| Tipo de relación | Cantidad |")
    lines.append("|------------------|----------|")
    for rel, count in sorted(edge_counts.items()):
        lines.append(f"| {rel} | {count} |")
    lines.append("")

    external_nodes = [
        d.get("name", n) for n, d in kg.nodes(data=True) if d.get("external", False)
    ]
    if external_nodes:
        libs = sorted(set(name for name in external_nodes if not name.startswith(".")))
        relative = sorted(set(name for name in external_nodes if name.startswith(".")))

        if libs:
            lines.append("### Dependencias Externas")
            lines.append("")
            for lib in libs:
                lines.append(f"- `{lib}`")
            lines.append("")

        if relative:
            lines.append("### Imports Relativos")
            lines.append("")
            for rel in relative:
                lines.append(f"- `{rel}`")
            lines.append("")

    return "\n".join(lines)


def _section_modules(
    modules: list[ModuleInfo],
    llm_index: dict[str, ModuleAnalysis],
) -> str:
    """Sección: Detalle por módulo (parser + LLM integrado)."""
    significant = [m for m in modules if m.loc > 0 and (m.classes or m.functions)]
    if not significant:
        return ""

    lines = ["## Módulos Principales", ""]

    for mod in sorted(significant, key=lambda m: m.filepath):
        lines.append(f"### `{mod.filepath}` ({mod.loc} LOC)")
        lines.append("")

        if mod.docstring:
            first_line = mod.docstring.split("\n")[0].strip()
            lines.append(f"*{first_line}*")
            lines.append("")

        # Análisis LLM integrado si disponible
        llm = llm_index.get(mod.filepath)
        if llm:
            lines.append(f"**Resumen:** {llm.summary}")
            lines.append("")
            if llm.responsibility:
                lines.append(f"**Responsabilidad:** {llm.responsibility}")
                lines.append("")
            if llm.patterns:
                lines.append(f"**Patrones detectados:** {', '.join(llm.patterns)}")
                lines.append("")

        if mod.classes:
            lines.append("**Clases:**")
            lines.append("")
            for cls in mod.classes:
                bases_str = f"({', '.join(cls.bases)})" if cls.bases else ""
                lines.append(f"- `{cls.name}{bases_str}`")
                if llm:
                    comp = next(
                        (
                            c
                            for c in llm.components
                            if c.name == cls.name and c.kind == "class"
                        ),
                        None,
                    )
                    if comp:
                        lines.append(f"  - {comp.purpose}")
                if cls.methods:
                    method_names = ", ".join(f"`{m.name}`" for m in cls.methods)
                    lines.append(f"  - Métodos: {method_names}")
            lines.append("")

        if mod.functions:
            lines.append("**Funciones:**")
            lines.append("")
            for func in mod.functions:
                lines.append(f"- `{func.name}()`")
                if llm:
                    comp = next(
                        (
                            c
                            for c in llm.components
                            if c.name == func.name and c.kind == "function"
                        ),
                        None,
                    )
                    if comp:
                        lines.append(f"  - {comp.purpose}")
            lines.append("")

        if llm and llm.key_relationships:
            lines.append("**Relaciones:** " + "; ".join(llm.key_relationships))
            lines.append("")

    return "\n".join(lines)


def _section_llm_analysis(llm_analyses: list[ModuleAnalysis]) -> str:
    """
    Sección DEDICADA al análisis LLM — consolidación completa.

    A diferencia de _section_modules (que integra el LLM en el detalle
    del parser), esta sección presenta el análisis LLM de forma autónoma
    y completa, incluyendo TODOS los campos de cada ModuleAnalysis.
    """
    if not llm_analyses:
        return ""

    lines = [
        "## Análisis Semántico (LLM)",
        "",
        f"*Análisis generado automáticamente para {len(llm_analyses)} módulos.*",
        "",
    ]

    for a in sorted(llm_analyses, key=lambda x: x.filepath):
        lines.append(f"### `{a.filepath}`")
        lines.append("")
        lines.append(f"**Resumen:** {a.summary}")
        lines.append("")

        if a.responsibility:
            lines.append(f"**Responsabilidad:** {a.responsibility}")
            lines.append("")

        if a.patterns:
            lines.append(f"**Patrones:** {', '.join(a.patterns)}")
            lines.append("")

        if a.components:
            lines.append("**Componentes:**")
            lines.append("")
            for comp in a.components:
                patterns_str = ""
                if comp.patterns:
                    patterns_str = f" — *Patrones: {', '.join(comp.patterns)}*"
                lines.append(
                    f"- **{comp.kind} `{comp.name}`**: {comp.purpose}{patterns_str}"
                )
            lines.append("")

        if a.key_relationships:
            lines.append("**Relaciones clave:**")
            lines.append("")
            for rel in a.key_relationships:
                lines.append(f"- {rel}")
            lines.append("")

        lines.append("---")
        lines.append("")

    return "\n".join(lines)


def _section_inheritance(modules: list[ModuleInfo]) -> str:
    inheritance: list[tuple[str, str, list[str]]] = []
    for mod in modules:
        for cls in mod.classes:
            if cls.bases:
                inheritance.append((mod.filepath, cls.name, cls.bases))

    if not inheritance:
        return ""

    lines = ["## Jerarquía de Clases", ""]
    for filepath, class_name, bases in sorted(inheritance):
        bases_str = ", ".join(f"`{b}`" for b in bases)
        lines.append(f"- `{class_name}` → hereda de {bases_str} *(en `{filepath}`)*")
    lines.append("")
    return "\n".join(lines)


def _section_errors(errors: list[str]) -> str:
    if not errors:
        return ""
    lines = ["## Errores Encontrados", ""]
    for err in errors:
        lines.append(f"- {err}")
    lines.append("")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────
# Composición del informe + exportación JSON
# ─────────────────────────────────────────────────────────────


def _compose_report(state: PipelineState) -> str:
    modules: list[ModuleInfo] = state.get("modules_analysis", [])
    kg = state.get("knowledge_graph")
    llm_analyses: list[ModuleAnalysis] = state.get("modules_llm_analysis", [])
    errors: list[str] = state.get("errors", [])
    repo_path = state.get("repo_path", "")

    llm_index = _build_llm_index(llm_analyses)

    sections = [
        _section_header(modules, kg, llm_analyses, repo_path),
        _section_structure(modules),
        _section_dependencies(kg),
        _section_modules(modules, llm_index),
        _section_llm_analysis(llm_analyses),
        _section_inheritance(modules),
        _section_errors(errors),
    ]

    return "\n".join(s for s in sections if s)


def _export_llm_json(
    llm_analyses: list[ModuleAnalysis],
    report_path: Path,
) -> str | None:
    """
    Exporta el análisis LLM completo como JSON junto al informe.

    El JSON contiene la lista completa de ModuleAnalysis tal como la
    produjo el LLM, sin pérdida de información. Esto permite:
    - Reutilizar el análisis para RAG sin re-ejecutar el LLM
    - Importar en dashboards o herramientas de visualización
    - Comparar análisis entre versiones del repositorio
    """
    if not llm_analyses:
        return None

    json_path = report_path.with_name(report_path.stem + "_llm_analysis.json")

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "modules_count": len(llm_analyses),
        "analyses": [a.model_dump() for a in llm_analyses],
    }

    try:
        json_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info(f"Análisis LLM exportado: {json_path}")
        return str(json_path)
    except OSError as exc:
        logger.warning(f"No se pudo exportar análisis LLM: {exc}")
        return None


# ─────────────────────────────────────────────────────────────
# Nodo principal
# ─────────────────────────────────────────────────────────────


def generate_report(state: PipelineState) -> dict[str, Any]:
    """
    Nodo LangGraph: genera informe Markdown + exporta JSON del LLM.

    Produce dos archivos:
      1. {repo}_{timestamp}.md — Informe completo
      2. {repo}_{timestamp}_llm_analysis.json — Análisis LLM exportado

    Lee: modules_analysis, knowledge_graph, modules_llm_analysis, errors
    Escribe: report_path, report_content, llm_export_path
    """
    repo_path = state.get("repo_path", "")
    repo_name = Path(repo_path).name if repo_path else "unknown"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    content = _compose_report(state)

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{repo_name}_{timestamp}.md"
    report_path = REPORTS_DIR / filename

    try:
        report_path.write_text(content, encoding="utf-8")
        logger.info(f"Informe generado: {report_path}")
    except OSError as exc:
        return {
            "report_path": "",
            "report_content": content,
            "errors": [f"[report] No se pudo escribir el informe: {exc}"],
        }

    # Exportar análisis LLM como JSON
    llm_analyses: list[ModuleAnalysis] = state.get("modules_llm_analysis", [])
    llm_json_path = _export_llm_json(llm_analyses, report_path)

    result: dict[str, Any] = {
        "report_path": str(report_path),
        "report_content": content,
        "errors": [],
    }

    if llm_json_path:
        logger.info(f"Análisis LLM exportado: {llm_json_path}")

    return result
