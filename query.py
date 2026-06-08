"""
query.py — Agente de consulta RAG interactivo con chat multiturno.

USO:
    python query.py                             # usa el índice del fake_repo
    python query.py --repo nombre_repo          # repo específico
    python query.py --repo nombre --no-graph    # sin consultas al grafo

FUNCIONAMIENTO:
──────────────
1. Carga el índice Chroma (embeddings) y el grafo NetworkX del repo.
2. Abre un chat interactivo en terminal.
3. Para cada pregunta del usuario:
   a) Busca en Chroma los fragmentos más relevantes (búsqueda semántica)
   b) Opcionalmente consulta el grafo (herencia, dependencias, llamadas)
   c) Construye un prompt con el contexto recuperado
   d) Genera una respuesta con Qwen3.5 via Ollama, citando fuentes
   e) Mantiene historial de conversación para preguntas de seguimiento

HERRAMIENTAS DEL AGENTE:
  - buscar_semantico: busca por similitud en Chroma
  - buscar_clase: encuentra una clase y su jerarquía en el grafo
  - buscar_modulo: muestra qué contiene un módulo
  - buscar_dependencias: qué importa un módulo
  - buscar_llamadas: qué llama a una función/método
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

import chromadb
import httpx
import networkx as nx

from nodes.index import OllamaEmbeddingFunction, CHROMA_BASE_DIR
from nodes.knowledge import build_knowledge_graph
from nodes.parse import parse_repo

logging.basicConfig(
    level=logging.WARNING,
    format="%(levelname)s │ %(message)s",
)
logger = logging.getLogger(__name__)

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
CHAT_MODEL = os.environ.get(
    "CHAT_MODEL", os.environ.get("ANALYZER_MODEL", "qwen3.5:9b")
)


# ─────────────────────────────────────────────────────────────
# Herramientas de búsqueda
# ─────────────────────────────────────────────────────────────


def search_semantic(collection: Any, query: str, n_results: int = 5) -> str:
    """Búsqueda semántica en Chroma. Retorna contexto formateado."""
    results = collection.query(
        query_texts=[query],
        n_results=n_results,
        include=["documents", "metadatas", "distances"],
    )

    if not results["documents"] or not results["documents"][0]:
        return "No se encontraron resultados relevantes."

    parts = []
    for doc, meta, dist in zip(
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
    ):
        relevance = max(0, 1 - dist)  # Convertir distancia a relevancia
        source = meta.get("filepath", "?")
        kind = meta.get("kind", "?")
        name = meta.get("name", "?")
        parts.append(
            f"[{kind}: {name} en {source}] (relevancia: {relevance:.2f})\n{doc}"
        )

    return "\n\n---\n\n".join(parts)


def search_class(graph: nx.MultiDiGraph, class_name: str) -> str:
    """Busca una clase en el grafo y muestra su jerarquía."""
    # Encontrar nodos de clase que coincidan
    matches = [
        (n, d)
        for n, d in graph.nodes(data=True)
        if d.get("kind") == "class" and d.get("name", "").lower() == class_name.lower()
    ]

    if not matches:
        # Búsqueda parcial
        matches = [
            (n, d)
            for n, d in graph.nodes(data=True)
            if d.get("kind") == "class"
            and class_name.lower() in d.get("name", "").lower()
        ]

    if not matches:
        return f"No se encontró la clase '{class_name}' en el grafo."

    parts = []
    for node_id, data in matches:
        lines = [f"Clase: {data.get('label', node_id)}"]
        lines.append(
            f"  Archivo: {data.get('filepath', '?')}, línea {data.get('lineno', '?')}"
        )
        if data.get("bases"):
            lines.append(f"  Hereda de: {', '.join(data['bases'])}")
        if data.get("docstring"):
            lines.append(f"  Descripción: {data['docstring'][:200]}")

        # Métodos (hijos CONTAINS)
        methods = [
            graph.nodes[v].get("label", v)
            for _, v, d in graph.edges(node_id, data=True)
            if d.get("relation") == "CONTAINS"
        ]
        if methods:
            lines.append(f"  Métodos: {', '.join(methods)}")

        # ¿Quién hereda de esta clase?
        children = [
            graph.nodes[u].get("label", u)
            for u, _, d in graph.edges(data=True)
            if _ == node_id and d.get("relation") == "INHERITS_FROM"
        ]
        # Corrección: buscar aristas entrantes
        children = [
            graph.nodes[u].get("label", u)
            for u, v, d in graph.edges(data=True)
            if v == node_id and d.get("relation") == "INHERITS_FROM"
        ]
        if children:
            lines.append(f"  Clases hijas: {', '.join(children)}")

        parts.append("\n".join(lines))

    return "\n\n".join(parts)


def search_module(graph: nx.MultiDiGraph, module_query: str) -> str:
    """Muestra el contenido de un módulo."""
    matches = [
        (n, d)
        for n, d in graph.nodes(data=True)
        if d.get("kind") == "module" and module_query.lower() in n.lower()
    ]

    if not matches:
        return f"No se encontró el módulo '{module_query}'."

    parts = []
    for node_id, data in matches:
        lines = [f"Módulo: {data.get('label', node_id)} ({data.get('loc', 0)} LOC)"]
        if data.get("docstring"):
            lines.append(f"  Descripción: {data['docstring'][:200]}")

        # Contenido
        children = [
            (graph.nodes[v].get("kind", "?"), graph.nodes[v].get("label", v))
            for _, v, d in graph.edges(node_id, data=True)
            if d.get("relation") == "CONTAINS"
        ]
        classes = [name for kind, name in children if kind == "class"]
        functions = [name for kind, name in children if kind == "function"]

        if classes:
            lines.append(f"  Clases: {', '.join(classes)}")
        if functions:
            lines.append(f"  Funciones: {', '.join(functions)}")

        parts.append("\n".join(lines))

    return "\n\n".join(parts)


def search_dependencies(graph: nx.MultiDiGraph, module_query: str) -> str:
    """Muestra las dependencias de un módulo."""
    matches = [
        n
        for n, d in graph.nodes(data=True)
        if d.get("kind") == "module" and module_query.lower() in n.lower()
    ]

    if not matches:
        return f"No se encontró el módulo '{module_query}'."

    parts = []
    for node_id in matches:
        label = graph.nodes[node_id].get("label", node_id)
        imports = {}
        for _, v, d in graph.edges(node_id, data=True):
            if d.get("relation") == "IMPORTS":
                mod_name = graph.nodes[v].get("name", v)
                imported = d.get("imported_name", "?")
                imports.setdefault(mod_name, []).append(imported)

        if imports:
            lines = [f"Dependencias de {label}:"]
            for mod, names in sorted(imports.items()):
                lines.append(f"  de {mod}: {', '.join(names)}")
            parts.append("\n".join(lines))
        else:
            parts.append(f"{label}: sin dependencias registradas.")

    return "\n\n".join(parts)


def search_calls(graph: nx.MultiDiGraph, func_name: str) -> str:
    """Busca llamadas desde/hacia una función."""
    matches = [
        (n, d)
        for n, d in graph.nodes(data=True)
        if d.get("kind") in ("function", "method")
        and func_name.lower() in d.get("name", "").lower()
    ]

    if not matches:
        return f"No se encontró la función '{func_name}'."

    parts = []
    for node_id, data in matches:
        label = data.get("label", node_id)
        lines = [f"Función: {label} (en {data.get('filepath', '?')})"]

        # ¿A quién llama?
        outgoing = [
            (graph.nodes[v].get("label", v), d.get("callee_raw", ""))
            for _, v, d in graph.edges(node_id, data=True)
            if d.get("relation") == "CALLS"
        ]
        if outgoing:
            lines.append("  Llama a:")
            for target, raw in outgoing:
                lines.append(f"    → {target}")

        # ¿Quién la llama?
        incoming = [
            graph.nodes[u].get("label", u)
            for u, v, d in graph.edges(data=True)
            if v == node_id and d.get("relation") == "CALLS"
        ]
        if incoming:
            lines.append("  Es llamada por:")
            for caller in incoming:
                lines.append(f"    ← {caller}")

        if not outgoing and not incoming:
            lines.append("  Sin llamadas resueltas registradas.")

        parts.append("\n".join(lines))

    return "\n\n".join(parts)


# ─────────────────────────────────────────────────────────────
# Motor de chat con Ollama
# ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
Eres un asistente experto en análisis de código Python. Tienes acceso a un \
repositorio que ha sido analizado y del que dispones de información estructurada.

Tu trabajo es responder preguntas sobre el repositorio usando SOLO la información \
del contexto proporcionado. Si no tienes información suficiente para responder, \
dilo claramente.

Reglas:
- Responde siempre en español.
- Cita las fuentes: indica el archivo y la línea cuando sea posible.
- Sé conciso pero completo.
- Si la pregunta requiere información que no está en el contexto, indícalo.
- No inventes información que no esté en el contexto proporcionado.\
"""


def _call_chat(
    messages: list[dict[str, str]],
    model: str = CHAT_MODEL,
) -> str:
    """Llama a Ollama chat API y retorna la respuesta como texto."""
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0.3,
            "num_ctx": 16384,
        },
    }

    try:
        with httpx.Client(timeout=120) as client:
            response = client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json=payload,
            )
            response.raise_for_status()
    except httpx.ConnectError:
        return (
            "Error: No se pudo conectar a Ollama. "
            "¿Está ejecutándose? Inicia con: ollama serve"
        )
    except httpx.TimeoutException:
        return "Error: Timeout esperando respuesta de Ollama."

    data = response.json()
    content = data.get("message", {}).get("content", "")
    # Limpiar tags de pensamiento de Qwen3
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    return content


def _gather_context(
    query: str,
    collection: Any,
    graph: nx.MultiDiGraph | None,
) -> str:
    """
    Recopila contexto relevante para una pregunta combinando
    búsqueda semántica y consultas al grafo.
    """
    parts = []

    # 1. Búsqueda semántica siempre
    top_k = int(os.environ.get("RAG_TOP_K", "5"))
    semantic_results = search_semantic(collection, query, n_results=top_k)
    parts.append("=== BÚSQUEDA SEMÁNTICA ===")
    parts.append(semantic_results)

    if graph is None:
        return "\n\n".join(parts)

    # 2. Detección heurística de consultas al grafo
    query_lower = query.lower()

    # ¿Pregunta sobre una clase?
    class_keywords = ["clase", "class", "hereda", "herencia", "extiende", "extends"]
    if any(kw in query_lower for kw in class_keywords):
        # Extraer posible nombre de clase (palabras que empiezan en mayúscula)
        words = query.split()
        candidates = [w.strip("?¿.,") for w in words if w[0:1].isupper() and len(w) > 1]
        for candidate in candidates:
            result = search_class(graph, candidate)
            if "No se encontró" not in result:
                parts.append(f"=== GRAFO: CLASE {candidate} ===")
                parts.append(result)

    # ¿Pregunta sobre dependencias o imports?
    dep_keywords = ["depende", "importa", "import", "dependencia", "usa", "utiliza"]
    if any(kw in query_lower for kw in dep_keywords):
        # Buscar nombre de módulo o archivo
        for word in query.split():
            word = word.strip("?¿.,")
            if "." in word or "/" in word or "\\" in word:
                result = search_dependencies(graph, word)
                if "No se encontró" not in result:
                    parts.append(f"=== GRAFO: DEPENDENCIAS {word} ===")
                    parts.append(result)

    # ¿Pregunta sobre llamadas?
    call_keywords = ["llama", "call", "invoca", "ejecuta", "usa la función"]
    if any(kw in query_lower for kw in call_keywords):
        words = query.split()
        candidates = [
            w.strip("?¿.,()") for w in words if w[0:1].islower() and len(w) > 2
        ]
        for candidate in candidates[:2]:
            result = search_calls(graph, candidate)
            if "No se encontró" not in result:
                parts.append(f"=== GRAFO: LLAMADAS {candidate} ===")
                parts.append(result)

    # ¿Pregunta sobre contenido de un módulo?
    mod_keywords = ["módulo", "modulo", "archivo", "fichero", "contiene"]
    if any(kw in query_lower for kw in mod_keywords):
        for word in query.split():
            word = word.strip("?¿.,")
            if "." in word or "/" in word:
                result = search_module(graph, word)
                if "No se encontró" not in result:
                    parts.append(f"=== GRAFO: MÓDULO {word} ===")
                    parts.append(result)

    return "\n\n".join(parts)


# ─────────────────────────────────────────────────────────────
# Chat interactivo
# ─────────────────────────────────────────────────────────────


def run_chat(
    collection: Any,
    graph: nx.MultiDiGraph | None,
    repo_name: str,
) -> None:
    """Bucle principal del chat interactivo multiturno."""
    print(f"\n{'═' * 60}")
    print(f"  🤖 Chat RAG — {repo_name}")
    print(f"{'═' * 60}")
    print(f"  Pregunta lo que quieras sobre el repositorio.")
    print(f"  Escribe 'salir' para terminar.")
    if graph:
        print(
            f"  Grafo cargado: {graph.number_of_nodes()} nodos, {graph.number_of_edges()} aristas"
        )
    print(f"  Índice: {collection.count()} chunks")
    print(f"  Modelo: {CHAT_MODEL}")
    print(f"{'─' * 60}\n")

    # Historial de conversación para multiturno
    history: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
    ]

    while True:
        try:
            user_input = input("  📝 Tú: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n\n  👋 ¡Hasta luego!")
            break

        if not user_input:
            continue
        if user_input.lower() in ("salir", "exit", "quit", "q"):
            print("\n  👋 ¡Hasta luego!")
            break

        # Recopilar contexto
        context = _gather_context(user_input, collection, graph)

        # Construir mensaje con contexto
        user_message = (
            f"Contexto recuperado del repositorio:\n\n"
            f"{context}\n\n"
            f"---\n\n"
            f"Pregunta del usuario: {user_input} /no_think"
        )

        history.append({"role": "user", "content": user_message})

        # Llamar al LLM
        print(f"\n  💭 Pensando...", end="", flush=True)
        response = _call_chat(history)
        print(f"\r  🤖 Asistente:\n")

        # Imprimir respuesta con sangría
        for line in response.split("\n"):
            print(f"      {line}")

        print()

        # Añadir respuesta al historial (para multiturno)
        history.append({"role": "assistant", "content": response})

        # Limitar historial para no exceder el contexto del modelo
        # Conservar system + últimos 10 turnos (5 pares user/assistant)
        if len(history) > 11:
            history = [history[0]] + history[-10:]


# ─────────────────────────────────────────────────────────────
# Punto de entrada
# ─────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Chat RAG interactivo sobre repositorios analizados",
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="Nombre del repo (directorio en ~/.repo-analyzer/chroma/)",
    )
    parser.add_argument(
        "--local",
        default=None,
        help="Path local al repo (reconstruye grafo en memoria)",
    )
    parser.add_argument(
        "--no-graph",
        action="store_true",
        help="Solo búsqueda semántica, sin consultas al grafo",
    )
    args = parser.parse_args()

    # ── Determinar repo ──
    if args.repo:
        repo_name = args.repo
        index_dir = CHROMA_BASE_DIR / repo_name
    elif args.local:
        repo_name = Path(args.local).resolve().name
        index_dir = CHROMA_BASE_DIR / repo_name
    else:
        repo_name = "fake_repo"
        index_dir = CHROMA_BASE_DIR / repo_name

    # ── Cargar índice Chroma ──
    if not index_dir.exists():
        print(f"\n  ❌ No se encontró el índice en {index_dir}")
        print(f"     Ejecuta primero: python main.py")
        print(f"     (esto crea el índice en Chroma)")
        sys.exit(1)

    try:
        client = chromadb.PersistentClient(path=str(index_dir))
        embedding_fn = OllamaEmbeddingFunction()
        collection = client.get_collection(
            name="repo_chunks",
            embedding_function=embedding_fn,
        )
    except Exception as exc:
        print(f"\n  ❌ Error cargando el índice: {exc}")
        sys.exit(1)

    # ── Cargar grafo (opcional) ──
    graph = None
    if not args.no_graph:
        local_path = args.local
        if local_path is None:
            local_path = str(Path(__file__).parent / "tests" / "fake_repo")
        local_path = str(Path(local_path).resolve())

        if Path(local_path).is_dir():
            r = parse_repo({"repo_path": local_path})
            if r.get("modules_analysis"):
                kg = build_knowledge_graph({"modules_analysis": r["modules_analysis"]})
                graph = kg.get("knowledge_graph")

    # ── Iniciar chat ──
    run_chat(collection, graph, repo_name)


if __name__ == "__main__":
    main()
