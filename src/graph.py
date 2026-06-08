"""
graph.py — Definición y compilación del grafo LangGraph.

PIPELINE:
  clone → (OK?) → parse → (modules?) → knowledge → analyze → report → index → END
"""

from __future__ import annotations

from langgraph.graph import END, StateGraph

from nodes.analyze import analyze_modules
from nodes.clone import clone_repo
from nodes.index import index_repository
from nodes.knowledge import build_knowledge_graph
from nodes.parse import parse_repo
from nodes.report import generate_report
from state import PipelineState


def _after_clone_router(state: PipelineState) -> str:
    if state.get("repo_path", ""):
        return "parse"
    return "abort"


def _after_parse_router(state: PipelineState) -> str:
    if state.get("modules_analysis", []):
        return "knowledge"
    return "abort"


def build_graph() -> StateGraph:
    graph = StateGraph(PipelineState)

    graph.add_node("clone", clone_repo)
    graph.add_node("parse", parse_repo)
    graph.add_node("knowledge", build_knowledge_graph)
    graph.add_node("analyze", analyze_modules)
    graph.add_node("report", generate_report)
    graph.add_node("index", index_repository)

    graph.set_entry_point("clone")

    graph.add_conditional_edges(
        "clone",
        _after_clone_router,
        {"parse": "parse", "abort": END},
    )
    graph.add_conditional_edges(
        "parse",
        _after_parse_router,
        {"knowledge": "knowledge", "abort": END},
    )

    graph.add_edge("knowledge", "analyze")
    graph.add_edge("analyze", "report")
    graph.add_edge("report", "index")
    graph.add_edge("index", END)

    return graph.compile()
