"""
main.py — Punto de entrada ejecutable del pipeline.

Modos:
  python main.py                                        # fake_repo local (parse + knowledge + analyze)
  python main.py --local path/to/dir                    # directorio local
  python main.py --no-llm                               # solo parse + knowledge, sin LLM
  python main.py https://github.com/user/repo           # flujo completo
  python main.py --json 2>nul > result.json             # salida JSON (Windows)

Configuración del modelo LLM (variables de entorno):
  ANALYZER_MODEL=qwen3.5:9b        modelo de Ollama
  OLLAMA_BASE_URL=http://...     URL de Ollama
  ANALYZER_TIMEOUT=180           timeout por módulo (segundos)
  ANALYZER_CACHE_DIR=~/.repo-analyzer/cache   directorio de caché

Requisito: pip install -e .
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from graph import build_graph
from nodes.analyze import analyze_modules
from nodes.index import index_repository
from nodes.knowledge import build_knowledge_graph
from nodes.parse import parse_repo
from nodes.report import generate_report
from state import ModuleAnalysis, ModuleInfo

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s │ %(name)s │ %(message)s",
)


def _print_summary(result: dict) -> None:
    """Imprime un resumen legible del resultado del pipeline."""
    modules = result.get("modules_analysis", [])
    errors = result.get("errors", [])
    kg = result.get("knowledge_graph")
    llm_analyses = result.get("modules_llm_analysis", [])

    print("\n" + "═" * 60)
    print("  RESULTADO DEL PIPELINE")
    print("═" * 60)

    if result.get("repo_path"):
        print(f"  Repo: {result['repo_path']}")

    print(f"  Módulos parseados: {len(modules)}")
    if llm_analyses:
        print(f"  Módulos analizados (LLM): {len(llm_analyses)}")
    print(f"  Errores:           {len(errors)}")
    print("─" * 60)

    # ── Módulos (parser) ──
    for i, mod in enumerate(modules, 1):
        if isinstance(mod, ModuleInfo):
            fp, loc = mod.filepath, mod.loc
            classes, functions = mod.classes, mod.functions
            docstring = mod.docstring
        else:
            fp = mod.get("filepath", "?")
            loc = mod.get("loc", 0)
            classes = mod.get("classes", [])
            functions = mod.get("functions", [])
            docstring = mod.get("docstring", "")

        print(f"\n  [{i}] {fp}  ({loc} LOC)")

        if docstring:
            print(f"      📄 {docstring.split(chr(10))[0][:60]}")

        for cls in classes:
            name = cls.name if hasattr(cls, "name") else cls.get("name")
            bases = cls.bases if hasattr(cls, "bases") else cls.get("bases", [])
            methods = cls.methods if hasattr(cls, "methods") else cls.get("methods", [])
            bases_str = f"({', '.join(bases)})" if bases else ""
            mnames = [m.name if hasattr(m, "name") else m.get("name") for m in methods]
            print(f"      🏛  class {name}{bases_str}")
            if mnames:
                print(f"          métodos: {', '.join(mnames)}")
            for m in methods:
                m_calls = m.calls if hasattr(m, "calls") else m.get("calls", [])
                resolved = [
                    c.resolved if hasattr(c, "resolved") else c.get("resolved", "")
                    for c in m_calls
                ]
                resolved = [r for r in resolved if r]
                if resolved:
                    mname = m.name if hasattr(m, "name") else m.get("name")
                    print(f"          {mname}() → {', '.join(resolved)}")

        if functions:
            fnames = [
                f.name if hasattr(f, "name") else f.get("name") for f in functions
            ]
            print(f"      ⚡ funciones: {', '.join(fnames)}")

    # ── Grafo de conocimiento ──
    if kg is not None:
        print("\n" + "─" * 60)
        print("  📊 GRAFO DE CONOCIMIENTO")
        n_nodes = kg.number_of_nodes()
        n_edges = kg.number_of_edges()
        internal = sum(1 for _, d in kg.nodes(data=True) if not d.get("external"))
        external = n_nodes - internal

        edge_counts: dict[str, int] = {}
        for _, _, d in kg.edges(data=True):
            rel = d.get("relation", "?")
            edge_counts[rel] = edge_counts.get(rel, 0) + 1

        print(f"    Nodos: {n_nodes} ({internal} internos, {external} externos)")
        print(f"    Aristas: {n_edges}")
        for rel, count in sorted(edge_counts.items()):
            print(f"      {rel}: {count}")

    # ── Análisis LLM ──
    if llm_analyses:
        print("\n" + "─" * 60)
        print("  🤖 ANÁLISIS LLM")
        for a in llm_analyses:
            if isinstance(a, ModuleAnalysis):
                fp = a.filepath
                summary = a.summary
                responsibility = a.responsibility
                patterns = a.patterns
                components = a.components
                relationships = a.key_relationships
            else:
                fp = a.get("filepath", "?")
                summary = a.get("summary", "")
                responsibility = a.get("responsibility", "")
                patterns = a.get("patterns", [])
                components = a.get("components", [])
                relationships = a.get("key_relationships", [])

            print(f"\n    📁 {fp}")
            print(f"       {summary}")
            if responsibility:
                print(f"       Responsabilidad: {responsibility}")
            if patterns:
                print(f"       Patrones: {', '.join(patterns)}")
            if components:
                for comp in components:
                    cname = comp.name if hasattr(comp, "name") else comp.get("name")
                    ckind = comp.kind if hasattr(comp, "kind") else comp.get("kind")
                    cpurpose = (
                        comp.purpose
                        if hasattr(comp, "purpose")
                        else comp.get("purpose")
                    )
                    print(f"         • {ckind} {cname}: {cpurpose}")
            if relationships:
                print(f"       Relaciones: {'; '.join(relationships)}")

    # ── Errores ──
    if errors:
        print("\n" + "─" * 60)
        print("  ⚠️  ERRORES:")
        for err in errors:
            print(f"    • {err}")

    print("\n" + "═" * 60)


def _print_json(result: dict) -> None:
    """Imprime resultado como JSON limpio."""
    modules = result.get("modules_analysis", [])
    serialized_modules = [
        m.model_dump() if isinstance(m, ModuleInfo) else m for m in modules
    ]

    llm = result.get("modules_llm_analysis", [])
    serialized_llm = [
        a.model_dump() if isinstance(a, ModuleAnalysis) else a for a in llm
    ]

    kg = result.get("knowledge_graph")
    kg_stats = None
    if kg is not None:
        edge_counts: dict[str, int] = {}
        for _, _, d in kg.edges(data=True):
            rel = d.get("relation", "?")
            edge_counts[rel] = edge_counts.get(rel, 0) + 1
        kg_stats = {
            "nodes": kg.number_of_nodes(),
            "edges": kg.number_of_edges(),
            "edge_types": edge_counts,
        }

    output = {
        "repo_url": result.get("repo_url", ""),
        "repo_path": result.get("repo_path", ""),
        "modules_analysis": serialized_modules,
        "knowledge_graph_stats": kg_stats,
        "modules_llm_analysis": serialized_llm,
        "report_path": result.get("report_path", ""),
        "index_path": result.get("index_path", ""),
        "errors": result.get("errors", []),
    }
    print(json.dumps(output, indent=2, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pipeline de análisis de repositorios Python",
    )
    parser.add_argument("target", nargs="?", default=None)
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Solo ejecutar parse + knowledge, sin análisis LLM",
    )
    args = parser.parse_args()

    def status(msg: str) -> None:
        print(msg, file=sys.stderr)

    if args.json:
        logging.disable(logging.CRITICAL)

    if args.local or args.target is None:
        local_path = args.target or str(Path(__file__).parent / "tests" / "fake_repo")
        local_path = str(Path(local_path).resolve())
        status(f"🔬 Modo local: parseando '{local_path}'")

        # Parse
        result = parse_repo({"repo_path": local_path})
        result["repo_path"] = local_path

        # Knowledge graph
        kg_result = build_knowledge_graph(
            {"modules_analysis": result["modules_analysis"]}
        )
        result["knowledge_graph"] = kg_result["knowledge_graph"]
        result["errors"] = result.get("errors", []) + kg_result.get("errors", [])

        # LLM analysis (salvo --no-llm)
        if not args.no_llm:
            llm_result = analyze_modules(
                {
                    "modules_analysis": result["modules_analysis"],
                    "repo_path": local_path,
                }
            )
            result["modules_llm_analysis"] = llm_result["modules_llm_analysis"]
            result["errors"] = result.get("errors", []) + llm_result.get("errors", [])

        # Report
        report_result = generate_report(result)
        result["report_path"] = report_result.get("report_path", "")
        result["report_content"] = report_result.get("report_content", "")
        result["errors"] = result.get("errors", []) + report_result.get("errors", [])

        # Index (RAG) — requiere Ollama para embeddings
        if not args.no_llm:
            index_result = index_repository(
                {
                    "modules_analysis": result["modules_analysis"],
                    "modules_llm_analysis": result.get("modules_llm_analysis", []),
                    "repo_path": local_path,
                }
            )
            result["index_path"] = index_result.get("index_path", "")
            result["errors"] = result.get("errors", []) + index_result.get("errors", [])

    else:
        url = args.target
        status(f"🌐 Modo remoto: clonando y parseando '{url}'")
        app = build_graph()
        result = app.invoke({"repo_url": url})

    if args.json:
        _print_json(result)
    else:
        _print_summary(result)

    # Mostrar ruta del informe (a stderr para no contaminar --json)
    report_path = result.get("report_path", "")
    if report_path:
        status(f"\n  📝 Informe guardado en: {report_path}")

    index_path = result.get("index_path", "")
    if index_path:
        status(f"  🔍 Índice RAG en: {index_path}")
        status(f"  💬 Para consultar: python query.py")

    if not result.get("modules_analysis") and result.get("errors"):
        sys.exit(1)


if __name__ == "__main__":
    main()
