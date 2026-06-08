"""
nodes/index.py — Nodo de indexación para RAG con Chroma + Ollama embeddings.

MODOS DE FRAGMENTACIÓN (variable de entorno CHUNK_MODE):
  component   — (default) un chunk por módulo + clase + función
  fixed       — tamaño fijo ~2000 chars con 200 de overlap
  parser_only — por componente pero sin descripciones LLM
  llm_only    — por componente pero sin info estructural del parser

Estos modos permiten ejecutar experimentos comparativos sin
modificar código. Ejemplo:
    set CHUNK_MODE=parser_only
    python main.py
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import chromadb
import httpx

from state import (
    ModuleAnalysis,
    ModuleInfo,
    PipelineState,
)

logger = logging.getLogger(__name__)

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "nomic-embed-text")
CHUNK_MODE = os.environ.get("CHUNK_MODE", "component")

CHROMA_BASE_DIR = Path(
    os.environ.get(
        "CHROMA_DIR",
        str(Path.home() / ".repo-analyzer" / "chroma"),
    )
)


# ─────────────────────────────────────────────────────────────
# Embedding function para Chroma via Ollama
# ─────────────────────────────────────────────────────────────


class OllamaEmbeddingFunction(chromadb.EmbeddingFunction):
    """Genera embeddings llamando a Ollama en local."""

    def __init__(self, model: str = EMBEDDING_MODEL, base_url: str = OLLAMA_BASE_URL):
        self.model = model
        self.base_url = base_url

    def __call__(self, input: list[str]) -> list[list[float]]:
        try:
            with httpx.Client(timeout=60) as client:
                response = client.post(
                    f"{self.base_url}/api/embed",
                    json={"model": self.model, "input": input},
                )
                response.raise_for_status()
            data = response.json()
            return data["embeddings"]
        except httpx.ConnectError:
            raise RuntimeError(
                f"No se pudo conectar a Ollama en {self.base_url}. "
                f"¿Está ejecutándose? Inicia con: ollama serve"
            )
        except Exception as exc:
            raise RuntimeError(f"Error generando embeddings: {exc}")


# ─────────────────────────────────────────────────────────────
# Helpers para construir texto de chunks
# ─────────────────────────────────────────────────────────────


def _build_method_signature(m) -> str:
    """Construye la firma textual de un método."""
    arg_parts = []
    for a in m.args:
        s = a.name
        if a.annotation:
            s += f": {a.annotation}"
        if a.default:
            s += f" = {a.default}"
        arg_parts.append(s)
    sig = f"{m.name}({', '.join(arg_parts)})"
    if m.return_annotation:
        sig += f" -> {m.return_annotation}"
    return sig


def _find_llm_component(llm, name: str, kind: str):
    """Busca un ComponentAnalysis por nombre y tipo."""
    if not llm:
        return None
    return next(
        (c for c in llm.components if c.name == name and c.kind == kind),
        None,
    )


# ─────────────────────────────────────────────────────────────
# MODO 1: component (default) — parser + LLM por componente
# ─────────────────────────────────────────────────────────────


def _chunks_component(
    modules: list[ModuleInfo],
    llm_index: dict[str, ModuleAnalysis],
) -> tuple[list[str], list[dict], list[str]]:
    documents, metadatas, ids = [], [], []

    for mod in modules:
        fp = mod.filepath
        llm = llm_index.get(fp)

        # Chunk de módulo
        parts = [f"Módulo: {fp}"]
        if mod.docstring:
            parts.append(f"Descripción: {mod.docstring}")
        if llm:
            parts.append(f"Resumen: {llm.summary}")
            if llm.responsibility:
                parts.append(f"Responsabilidad: {llm.responsibility}")
            if llm.patterns:
                parts.append(f"Patrones: {', '.join(llm.patterns)}")
            if llm.key_relationships:
                parts.append(f"Relaciones: {'; '.join(llm.key_relationships)}")
        if mod.classes:
            parts.append(f"Clases: {', '.join(c.name for c in mod.classes)}")
        if mod.functions:
            parts.append(f"Funciones: {', '.join(f.name for f in mod.functions)}")
        parts.append(f"Líneas de código: {mod.loc}")

        documents.append("\n".join(parts))
        metadatas.append({"filepath": fp, "kind": "module", "name": fp})
        ids.append(f"module:{fp}")

        # Chunks de clases
        for cls in mod.classes:
            parts = [f"Clase: {cls.name}", f"Archivo: {fp}, línea {cls.lineno}"]
            if cls.bases:
                parts.append(f"Hereda de: {', '.join(cls.bases)}")
            if cls.docstring:
                parts.append(f"Descripción: {cls.docstring}")
            if cls.decorators:
                parts.append(f"Decoradores: {', '.join(cls.decorators)}")
            if cls.methods:
                sigs = [_build_method_signature(m) for m in cls.methods]
                parts.append(f"Métodos: {'; '.join(sigs)}")
            comp = _find_llm_component(llm, cls.name, "class")
            if comp:
                parts.append(f"Propósito (LLM): {comp.purpose}")
                if comp.patterns:
                    parts.append(f"Patrones: {', '.join(comp.patterns)}")

            documents.append("\n".join(parts))
            metadatas.append(
                {
                    "filepath": fp,
                    "kind": "class",
                    "name": cls.name,
                    "lineno": str(cls.lineno),
                }
            )
            ids.append(f"class:{fp}::{cls.name}")

        # Chunks de funciones
        for func in mod.functions:
            parts = [f"Función: {func.name}", f"Archivo: {fp}, línea {func.lineno}"]
            if func.is_async:
                parts.append("Tipo: async")
            parts.append(f"Firma: {_build_method_signature(func)}")
            if func.docstring:
                parts.append(f"Descripción: {func.docstring}")
            if func.decorators:
                parts.append(f"Decoradores: {', '.join(func.decorators)}")
            comp = _find_llm_component(llm, func.name, "function")
            if comp:
                parts.append(f"Propósito (LLM): {comp.purpose}")

            documents.append("\n".join(parts))
            metadatas.append(
                {
                    "filepath": fp,
                    "kind": "function",
                    "name": func.name,
                    "lineno": str(func.lineno),
                }
            )
            ids.append(f"func:{fp}::{func.name}")

    return documents, metadatas, ids


# ─────────────────────────────────────────────────────────────
# MODO 2: fixed — tamaño fijo con overlap
# ─────────────────────────────────────────────────────────────


def _fixed_split(text: str, size: int = 2000, overlap: int = 200) -> list[str]:
    """Split por caracteres (~500 tokens ≈ 2000 chars)."""
    chunks = []
    start = 0
    while start < len(text):
        end = start + size
        chunks.append(text[start:end])
        start = end - overlap
    return [c for c in chunks if c.strip()]


def _chunks_fixed(
    modules: list[ModuleInfo],
    llm_index: dict[str, ModuleAnalysis],
) -> tuple[list[str], list[dict], list[str]]:
    documents, metadatas, ids = [], [], []

    for mod in modules:
        fp = mod.filepath
        llm = llm_index.get(fp)

        # Concatenar toda la info del módulo en un solo texto
        parts = [f"Módulo: {fp}"]
        if mod.docstring:
            parts.append(f"Descripción: {mod.docstring}")
        if llm:
            parts.append(f"Resumen: {llm.summary}")
            if llm.responsibility:
                parts.append(f"Responsabilidad: {llm.responsibility}")
            if llm.patterns:
                parts.append(f"Patrones: {', '.join(llm.patterns)}")
        parts.append(f"LOC: {mod.loc}")

        for cls in mod.classes:
            parts.append(f"\nClase: {cls.name}")
            if cls.bases:
                parts.append(f"Hereda de: {', '.join(cls.bases)}")
            if cls.docstring:
                parts.append(f"Descripción: {cls.docstring}")
            if cls.methods:
                sigs = [_build_method_signature(m) for m in cls.methods]
                parts.append(f"Métodos: {'; '.join(sigs)}")
            comp = _find_llm_component(llm, cls.name, "class")
            if comp:
                parts.append(f"Propósito: {comp.purpose}")

        for func in mod.functions:
            parts.append(f"\nFunción: {func.name}")
            parts.append(f"Firma: {_build_method_signature(func)}")
            if func.docstring:
                parts.append(f"Descripción: {func.docstring}")
            comp = _find_llm_component(llm, func.name, "function")
            if comp:
                parts.append(f"Propósito: {comp.purpose}")

        full_text = "\n".join(parts)
        splits = _fixed_split(full_text)

        for i, split in enumerate(splits):
            documents.append(split)
            metadatas.append(
                {"filepath": fp, "kind": "fixed_chunk", "name": f"{fp}::chunk_{i}"}
            )
            ids.append(f"fixed:{fp}::chunk_{i}")

    return documents, metadatas, ids


# ─────────────────────────────────────────────────────────────
# MODO 3: parser_only — por componente, sin LLM
# ─────────────────────────────────────────────────────────────


def _chunks_parser_only(
    modules: list[ModuleInfo],
    llm_index: dict[str, ModuleAnalysis],
) -> tuple[list[str], list[dict], list[str]]:
    # Reutilizar la lógica de componente pero sin LLM
    return _chunks_component(modules, {})  # dict vacío = sin análisis LLM


# ─────────────────────────────────────────────────────────────
# MODO 4: llm_only — por componente, sin info del parser
# ─────────────────────────────────────────────────────────────


def _chunks_llm_only(
    modules: list[ModuleInfo],
    llm_index: dict[str, ModuleAnalysis],
) -> tuple[list[str], list[dict], list[str]]:
    documents, metadatas, ids = [], [], []

    for mod in modules:
        fp = mod.filepath
        llm = llm_index.get(fp)
        if not llm:
            continue  # Sin análisis LLM, no hay chunk que generar

        # Chunk de módulo (solo LLM)
        parts = [f"Módulo: {fp}"]
        parts.append(f"Resumen: {llm.summary}")
        if llm.responsibility:
            parts.append(f"Responsabilidad: {llm.responsibility}")
        if llm.patterns:
            parts.append(f"Patrones: {', '.join(llm.patterns)}")
        if llm.key_relationships:
            parts.append(f"Relaciones: {'; '.join(llm.key_relationships)}")
        # Nombres de componentes (sin firmas ni detalles del parser)
        if llm.components:
            comp_names = [f"{c.kind} {c.name}" for c in llm.components]
            parts.append(f"Componentes: {', '.join(comp_names)}")

        documents.append("\n".join(parts))
        metadatas.append({"filepath": fp, "kind": "module", "name": fp})
        ids.append(f"module:{fp}")

        # Chunks por componente (solo propósito LLM, sin firma/args/bases)
        for comp in llm.components:
            parts = [f"{'Clase' if comp.kind == 'class' else 'Función'}: {comp.name}"]
            parts.append(f"Archivo: {fp}")
            parts.append(f"Propósito: {comp.purpose}")
            if comp.patterns:
                parts.append(f"Patrones: {', '.join(comp.patterns)}")

            documents.append("\n".join(parts))
            metadatas.append({"filepath": fp, "kind": comp.kind, "name": comp.name})
            ids.append(f"{comp.kind}:{fp}::{comp.name}")

    return documents, metadatas, ids


# ─────────────────────────────────────────────────────────────
# Dispatcher de estrategias
# ─────────────────────────────────────────────────────────────

CHUNK_STRATEGIES = {
    "component": _chunks_component,
    "fixed": _chunks_fixed,
    "parser_only": _chunks_parser_only,
    "llm_only": _chunks_llm_only,
}


def _build_chunks(
    modules: list[ModuleInfo],
    llm_index: dict[str, ModuleAnalysis],
) -> tuple[list[str], list[dict], list[str]]:
    mode = os.environ.get("CHUNK_MODE", "component")
    strategy = CHUNK_STRATEGIES.get(mode)

    if strategy is None:
        logger.warning(
            f"CHUNK_MODE='{mode}' no reconocido. "
            f"Opciones: {list(CHUNK_STRATEGIES.keys())}. Usando 'component'."
        )
        strategy = _chunks_component

    logger.info(f"Estrategia de chunking: {mode}")
    return strategy(modules, llm_index)


# ─────────────────────────────────────────────────────────────
# Nodo principal
# ─────────────────────────────────────────────────────────────


def index_repository(state: PipelineState) -> dict[str, Any]:
    """
    Nodo LangGraph: indexa el repositorio en Chroma para RAG.

    Configuración via variables de entorno:
      CHUNK_MODE     — component | fixed | parser_only | llm_only
      EMBEDDING_MODEL — modelo de embeddings (default: nomic-embed-text)
    """
    modules: list[ModuleInfo] = state.get("modules_analysis", [])
    llm_analyses: list[ModuleAnalysis] = state.get("modules_llm_analysis", [])
    repo_path = state.get("repo_path", "")

    if not modules:
        return {
            "index_path": "",
            "errors": ["[index] No hay módulos para indexar."],
        }

    repo_name = Path(repo_path).name if repo_path else "unknown"
    index_dir = CHROMA_BASE_DIR / repo_name

    llm_index = {a.filepath: a for a in llm_analyses}

    documents, metadatas, ids = _build_chunks(modules, llm_index)

    logger.info(f"Indexando {len(documents)} chunks en Chroma ({index_dir})...")

    try:
        client = chromadb.PersistentClient(path=str(index_dir))

        try:
            client.delete_collection("repo_chunks")
        except Exception:
            pass

        embedding_fn = OllamaEmbeddingFunction()
        collection = client.create_collection(
            name="repo_chunks",
            embedding_function=embedding_fn,
            metadata={"repo_name": repo_name},
        )

        batch_size = 50
        for i in range(0, len(documents), batch_size):
            end = min(i + batch_size, len(documents))
            collection.add(
                documents=documents[i:end],
                metadatas=metadatas[i:end],
                ids=ids[i:end],
            )

        logger.info(f"Indexación completada: {collection.count()} chunks en colección.")

    except RuntimeError as exc:
        return {"index_path": "", "errors": [f"[index] {exc}"]}
    except Exception as exc:
        return {
            "index_path": "",
            "errors": [f"[index] Error indexando en Chroma: {exc}"],
        }

    return {"index_path": str(index_dir), "errors": []}
