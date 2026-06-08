"""
app.py — Interfaz gráfica del agente RAG con Gradio.

USO:
    python app.py                          # usa fake_repo
    python app.py --repo nombre_repo       # repo indexado específico
    python app.py --local path/to/dir      # repo local

Se abre automáticamente en el navegador en http://localhost:7860

FUNCIONALIDADES:
  - Chat interactivo multiturno (estilo ChatGPT)
  - Botón para abrir la visualización del grafo
  - Indicadores de estado (grafo, índice, modelo)
  - Historial de conversación con scroll
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import webbrowser
from pathlib import Path
from typing import Any

import gradio as gr
import httpx

# ─────────────────────────────────────────────────────────────
# Imports del proyecto (requiere pip install -e .)
# ─────────────────────────────────────────────────────────────

try:
    import chromadb
    import networkx as nx
    from nodes.index import OllamaEmbeddingFunction, CHROMA_BASE_DIR
    from nodes.knowledge import build_knowledge_graph
    from nodes.parse import parse_repo
except ImportError as e:
    print(f"Error importando módulos del proyecto: {e}")
    print("Asegúrate de haber ejecutado: pip install -e .")
    sys.exit(1)

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
CHAT_MODEL = os.environ.get(
    "CHAT_MODEL", os.environ.get("ANALYZER_MODEL", "qwen3.5:9b")
)


# ─────────────────────────────────────────────────────────────
# Herramientas de búsqueda (mismas que query.py)
# ─────────────────────────────────────────────────────────────


def search_semantic(collection: Any, query: str, n_results: int = 5) -> str:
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
        relevance = max(0, 1 - dist)
        source = meta.get("filepath", "?")
        kind = meta.get("kind", "?")
        name = meta.get("name", "?")
        parts.append(
            f"[{kind}: {name} en {source}] (relevancia: {relevance:.2f})\n{doc}"
        )
    return "\n\n---\n\n".join(parts)


def search_class(graph: nx.MultiDiGraph, class_name: str) -> str:
    matches = [
        (n, d)
        for n, d in graph.nodes(data=True)
        if d.get("kind") == "class" and class_name.lower() in d.get("name", "").lower()
    ]
    if not matches:
        return ""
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
        methods = [
            graph.nodes[v].get("label", v)
            for _, v, d in graph.edges(node_id, data=True)
            if d.get("relation") == "CONTAINS"
        ]
        if methods:
            lines.append(f"  Métodos: {', '.join(methods)}")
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
    matches = [
        (n, d)
        for n, d in graph.nodes(data=True)
        if d.get("kind") == "module" and module_query.lower() in n.lower()
    ]
    if not matches:
        return ""
    parts = []
    for node_id, data in matches:
        lines = [f"Módulo: {data.get('label', node_id)} ({data.get('loc', 0)} LOC)"]
        if data.get("docstring"):
            lines.append(f"  Descripción: {data['docstring'][:200]}")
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
    matches = [
        n
        for n, d in graph.nodes(data=True)
        if d.get("kind") == "module" and module_query.lower() in n.lower()
    ]
    if not matches:
        return ""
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
    return "\n\n".join(parts)


def gather_context(
    query: str,
    collection: Any,
    graph: nx.MultiDiGraph | None,
) -> str:
    top_k = int(os.environ.get("RAG_TOP_K", "5"))
    parts = [
        "=== BÚSQUEDA SEMÁNTICA ===",
        search_semantic(collection, query, n_results=top_k),
    ]

    if graph is None:
        return "\n\n".join(parts)

    query_lower = query.lower()

    # Detección heurística de herramientas del grafo
    class_kw = ["clase", "class", "hereda", "herencia", "extiende"]
    if any(kw in query_lower for kw in class_kw):
        words = query.split()
        candidates = [w.strip("?¿.,") for w in words if w[0:1].isupper() and len(w) > 1]
        for c in candidates:
            r = search_class(graph, c)
            if r:
                parts.append(f"=== GRAFO: CLASE {c} ===\n{r}")

    dep_kw = ["depende", "importa", "import", "dependencia", "usa", "utiliza"]
    if any(kw in query_lower for kw in dep_kw):
        for word in query.split():
            word = word.strip("?¿.,")
            if "." in word or "/" in word or len(word) > 3:
                r = search_dependencies(graph, word)
                if r:
                    parts.append(f"=== GRAFO: DEPENDENCIAS {word} ===\n{r}")

    mod_kw = ["módulo", "modulo", "archivo", "fichero", "contiene"]
    if any(kw in query_lower for kw in mod_kw):
        for word in query.split():
            word = word.strip("?¿.,")
            if "." in word or "/" in word:
                r = search_module(graph, word)
                if r:
                    parts.append(f"=== GRAFO: MÓDULO {word} ===\n{r}")

    return "\n\n".join(parts)


# ─────────────────────────────────────────────────────────────
# Cliente LLM
# ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
Eres un asistente experto en análisis de código Python. Tienes acceso a un \
repositorio que ha sido analizado y del que dispones de información estructurada.

Reglas:
- Responde siempre en español.
- Cita las fuentes: indica el archivo y la línea cuando sea posible.
- Sé conciso pero completo.
- Si no tienes información suficiente para responder, dilo claramente.
- No inventes información que no esté en el contexto proporcionado.\
"""


def call_chat(messages: list[dict[str, str]]) -> str:
    payload = {
        "model": CHAT_MODEL,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0.3, "num_ctx": 16384},
    }
    try:
        with httpx.Client(timeout=120) as client:
            response = client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json=payload,
            )
            response.raise_for_status()
    except httpx.ConnectError:
        return "❌ No se pudo conectar a Ollama. ¿Está ejecutándose? Inicia con: `ollama serve`"
    except httpx.TimeoutException:
        return "❌ Timeout esperando respuesta de Ollama."
    except Exception as e:
        return f"❌ Error: {e}"

    data = response.json()
    content = data.get("message", {}).get("content", "")
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    return content


# ─────────────────────────────────────────────────────────────
# Estado global de la app
# ─────────────────────────────────────────────────────────────

APP_STATE: dict[str, Any] = {
    "collection": None,
    "graph": None,
    "repo_name": "",
    "repo_path": "",
    "history": [],  # historial para el LLM (no el de Gradio)
}


def init_app(repo_name: str, repo_path: str | None = None) -> str:
    """Inicializa la colección Chroma y el grafo NetworkX."""
    index_dir = CHROMA_BASE_DIR / repo_name

    if not index_dir.exists():
        return (
            f"❌ No se encontró el índice en {index_dir}\n"
            f"Ejecuta primero: `python main.py`"
        )

    try:
        client = chromadb.PersistentClient(path=str(index_dir))
        embedding_fn = OllamaEmbeddingFunction()
        collection = client.get_collection(
            name="repo_chunks",
            embedding_function=embedding_fn,
        )
        APP_STATE["collection"] = collection
        APP_STATE["repo_name"] = repo_name
    except Exception as exc:
        return f"❌ Error cargando el índice: {exc}"

    # Cargar grafo
    if repo_path and Path(repo_path).is_dir():
        APP_STATE["repo_path"] = repo_path
        r = parse_repo({"repo_path": repo_path})
        if r.get("modules_analysis"):
            kg = build_knowledge_graph({"modules_analysis": r["modules_analysis"]})
            APP_STATE["graph"] = kg.get("knowledge_graph")

    # Inicializar historial LLM
    APP_STATE["history"] = [{"role": "system", "content": SYSTEM_PROMPT}]

    graph = APP_STATE["graph"]
    n_chunks = collection.count()
    graph_info = ""
    if graph:
        graph_info = f" | Grafo: {graph.number_of_nodes()} nodos, {graph.number_of_edges()} aristas"

    return (
        f"✅ Conectado a **{repo_name}**\n\n"
        f"📊 Índice: {n_chunks} chunks{graph_info}\n\n"
        f"🤖 Modelo: {CHAT_MODEL}"
    )


# ─────────────────────────────────────────────────────────────
# Handler del chat
# ─────────────────────────────────────────────────────────────


def chat_handler(
    user_message: str,
    chat_history: list[dict],
) -> tuple[list[dict], str]:
    """Procesa un mensaje del usuario y retorna el historial actualizado."""
    if not user_message.strip():
        return chat_history, ""

    collection = APP_STATE.get("collection")
    if collection is None:
        chat_history.append({"role": "user", "content": user_message})
        chat_history.append(
            {
                "role": "assistant",
                "content": "❌ No hay índice cargado. Ejecuta primero `python main.py`.",
            }
        )
        return chat_history, ""

    graph = APP_STATE.get("graph")

    # Recopilar contexto
    context = gather_context(user_message, collection, graph)

    # Construir mensaje con contexto para el LLM
    llm_message = (
        f"Contexto recuperado del repositorio:\n\n{context}\n\n"
        f"---\n\nPregunta del usuario: {user_message} /no_think"
    )

    # Añadir al historial LLM
    APP_STATE["history"].append({"role": "user", "content": llm_message})

    # Llamar al LLM
    response = call_chat(APP_STATE["history"])

    # Añadir respuesta al historial LLM
    APP_STATE["history"].append({"role": "assistant", "content": response})

    # Limitar historial LLM (system + últimos 10 turnos)
    if len(APP_STATE["history"]) > 11:
        APP_STATE["history"] = [APP_STATE["history"][0]] + APP_STATE["history"][-10:]

    # Actualizar historial de Gradio (muestra el mensaje original, no el contexto)
    chat_history.append({"role": "user", "content": user_message})
    chat_history.append({"role": "assistant", "content": response})

    return chat_history, ""


# ─────────────────────────────────────────────────────────────
# Visualización del grafo
# ─────────────────────────────────────────────────────────────


def open_graph_visualization() -> str:
    """Genera la visualización HTML del grafo y la abre en el navegador."""
    try:
        from tools.visualize import generate_visualization
    except ImportError:
        return "❌ No se pudo importar tools.visualize"

    repo_path = APP_STATE.get("repo_path", "")
    if not repo_path:
        return "❌ No hay repositorio cargado. Usa --local al iniciar."

    try:
        path = generate_visualization(
            repo_path=repo_path,
            open_browser=True,
        )
        return f"✅ Visualización abierta en el navegador: {path}"
    except Exception as exc:
        return f"❌ Error generando visualización: {exc}"


def clear_chat() -> tuple[list, str]:
    """Limpia el historial del chat."""
    APP_STATE["history"] = [{"role": "system", "content": SYSTEM_PROMPT}]
    return [], ""


# ─────────────────────────────────────────────────────────────
# Interfaz Gradio
# ─────────────────────────────────────────────────────────────


def create_interface(status_text: str) -> gr.Blocks:
    with gr.Blocks(
        title=f"repo-analyzer — {APP_STATE.get('repo_name', '')}",
    ) as demo:

        gr.Markdown(
            f"# 🔍 repo-analyzer\n" f"### Consulta tu repositorio en lenguaje natural"
        )

        with gr.Row():
            with gr.Column(scale=1):
                status = gr.Markdown(value=status_text)
                graph_btn = gr.Button(
                    "📊 Abrir visualización del grafo",
                    variant="secondary",
                )
                graph_output = gr.Markdown()
                clear_btn = gr.Button("🗑️ Limpiar chat", variant="secondary")

                gr.Markdown(
                    "---\n"
                    "**Ejemplos de preguntas:**\n"
                    "- ¿Qué clases heredan de TaskFlowError?\n"
                    "- ¿Qué contiene src/models/types.py?\n"
                    "- ¿Qué patrones de diseño se usan?\n"
                    "- ¿Qué hace el servicio de tareas?\n"
                )

            with gr.Column(scale=3):
                chatbot = gr.Chatbot(
                    label="Chat",
                    height=500,
                    placeholder="Haz una pregunta sobre el repositorio...",
                )
                with gr.Row():
                    msg_input = gr.Textbox(
                        label="Tu pregunta",
                        placeholder="Escribe aquí tu pregunta...",
                        scale=5,
                        show_label=False,
                        lines=1,
                    )
                    send_btn = gr.Button("Enviar", variant="primary", scale=1)

        # ── Eventos ──
        send_btn.click(
            fn=chat_handler,
            inputs=[msg_input, chatbot],
            outputs=[chatbot, msg_input],
        )

        msg_input.submit(
            fn=chat_handler,
            inputs=[msg_input, chatbot],
            outputs=[chatbot, msg_input],
        )

        graph_btn.click(
            fn=open_graph_visualization,
            outputs=[graph_output],
        )

        clear_btn.click(
            fn=clear_chat,
            outputs=[chatbot, msg_input],
        )

    return demo


# ─────────────────────────────────────────────────────────────
# Punto de entrada
# ─────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Interfaz gráfica del agente RAG",
    )
    parser.add_argument("--repo", default=None, help="Nombre del repo indexado")
    parser.add_argument("--local", default=None, help="Path local al repo")
    parser.add_argument("--port", type=int, default=7860, help="Puerto del servidor")
    parser.add_argument("--share", action="store_true", help="Crear enlace público")
    args = parser.parse_args()

    # Determinar repo
    if args.local:
        local_path = str(Path(args.local).resolve())
        repo_name = Path(local_path).name
    elif args.repo:
        repo_name = args.repo
        local_path = None
    else:
        local_path = str(Path(__file__).parent / "tests" / "fake_repo")
        local_path = str(Path(local_path).resolve())
        repo_name = "fake_repo"

    # Inicializar
    status_text = init_app(repo_name, local_path)

    # Crear y lanzar interfaz
    demo = create_interface(status_text)
    demo.launch(
        server_port=args.port,
        share=args.share,
        inbrowser=True,
        theme=gr.themes.Soft(),
        css="footer { display: none !important; }",
    )


if __name__ == "__main__":
    main()
