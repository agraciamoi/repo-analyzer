"""
nodes/clone.py — Nodo que clona un repositorio Git.

FILOSOFÍA DE UN NODO LANGGRAPH
──────────────────────────────
Un nodo es una función pura: (State) -> dict.
  - Recibe el estado COMPLETO (aunque solo lea lo que necesita).
  - Devuelve un dict PARCIAL con solo los campos que modifica.
  - NUNCA muta el estado directamente.
  - Si falla, devuelve el error en el campo `errors` para que
    el grafo decida qué hacer (parar, reintentar, etc.).

ESTE NODO EN CONCRETO
─────────────────────
  Entrada:  state["repo_url"]
  Salida:   {"repo_path": "...", "errors": [...]}

  1. Valida que la URL parezca un repo Git legítimo.
  2. Si el directorio destino ya existe (ejecución previa), lo borra.
  3. Ejecuta `git clone --depth 1` (shallow clone — solo el último commit).
  4. Si algo falla, captura el error y lo devuelve en `errors`.

¿POR QUÉ --depth 1?
────────────────────
Un shallow clone descarga solo el último commit, no todo el historial.
Para analizar código esto es suficiente y puede reducir el tiempo de
clonado de minutos a segundos en repos grandes (e.g. django, cpython).
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

# Importamos el tipo del estado. En producción podrías usar TYPE_CHECKING
# para evitar imports circulares, pero aquí es directo.
from state import PipelineState


# ─────────────────────────────────────────────────────────────
# Configuración
# ─────────────────────────────────────────────────────────────

# Directorio base donde se clonarán los repos.
# Usamos /tmp para que el OS lo limpie eventualmente.
CLONE_BASE_DIR = Path(tempfile.gettempdir()) / "langgraph_repos"

# Regex para validar URLs de Git.
# Acepta:
#   - HTTPS: https://github.com/user/repo.git
#   - HTTPS sin .git: https://github.com/user/repo
#   - SSH: git@github.com:user/repo.git
#
# NO acepta:
#   - Paths locales (seguridad — no queremos que alguien pase /etc/passwd)
#   - URLs de FTP u otros protocolos
#   - URLs malformadas
GIT_URL_PATTERN = re.compile(
    r"^("
    r"https?://[\w.\-]+/[\w.\-/]+"  # HTTPS
    r"|"
    r"git@[\w.\-]+:[\w.\-/]+"  # SSH
    r")"
    r"(\.git)?/?$"  # .git opcional al final
)

# Timeout para el clone en segundos.
# 120s es generoso — si tarda más, probablemente hay un problema de red.
CLONE_TIMEOUT_SECONDS = 120


# ─────────────────────────────────────────────────────────────
# Funciones auxiliares
# ─────────────────────────────────────────────────────────────


def _validate_url(url: str) -> str | None:
    """
    Valida que la URL parezca un repositorio Git.

    Retorna None si es válida, o un mensaje de error si no lo es.

    ¿Por qué retornar el error en vez de lanzar excepción?
    Porque en LangGraph preferimos control de flujo explícito.
    El nodo decide qué hacer con el error (meterlo en state["errors"])
    en vez de dejar que una excepción rompa el grafo.
    """
    if not url or not isinstance(url, str):
        return "repo_url está vacío o no es un string."

    url = url.strip()

    if not GIT_URL_PATTERN.match(url):
        return (
            f"URL no parece un repositorio Git válido: '{url}'. "
            f"Se esperaba HTTPS (https://github.com/user/repo) "
            f"o SSH (git@github.com:user/repo.git)."
        )

    return None  # Todo OK


def _build_clone_path(url: str) -> Path:
    """
    Genera un path único y determinista para clonar el repo.

    Usamos un hash de la URL para evitar colisiones y caracteres
    problemáticos en el nombre del directorio. Añadimos un prefijo
    legible (los últimos dos segmentos de la URL, típicamente user/repo)
    para que sea debuggeable.

    Ejemplo:
      url = "https://github.com/fastapi/fastapi.git"
      path = /tmp/langgraph_repos/fastapi_fastapi_a1b2c3d4/

    ¿Por qué determinista? Porque si corres el pipeline dos veces con
    la misma URL, apunta al mismo directorio — y el paso de limpieza
    lo borra antes de re-clonar. Sin sorpresas.
    """
    # Extraer las últimas partes legibles de la URL
    clean = url.rstrip("/").removesuffix(".git")
    parts = clean.split("/")[-2:]  # e.g. ["fastapi", "fastapi"]
    slug = "_".join(parts)
    # Sanitizar: solo alfanuméricos y guiones bajos
    slug = re.sub(r"[^\w]", "_", slug)

    # Hash corto para unicidad
    url_hash = hashlib.md5(url.encode()).hexdigest()[:8]

    return CLONE_BASE_DIR / f"{slug}_{url_hash}"


# ─────────────────────────────────────────────────────────────
# Nodo principal
# ─────────────────────────────────────────────────────────────


def clone_repo(state: PipelineState) -> dict[str, Any]:
    """
    Nodo LangGraph: clona un repositorio Git.

    Parámetros (del estado):
        state["repo_url"]: URL del repositorio a clonar.

    Retorna (dict parcial para mergear en el estado):
        {
            "repo_path": str,       # Path donde se clonó (o "" si falló)
            "errors": list[str]     # Lista vacía si OK, o con el error
        }

    NOTAS SOBRE EL DISEÑO:
    ───────────────────────
    - Devolvemos SIEMPRE ambos campos. Así el siguiente nodo puede
      chequear `if not state["repo_path"]:` para saber si hubo error.

    - Los errores van en una lista (no un string) porque el campo
      tiene un reducer `operator.add` — se acumulan con los de otros nodos.

    - No lanzamos excepciones. Un nodo que lanza una excepción no manejada
      rompe todo el grafo. Preferimos degradación elegante.
    """
    repo_url: str = state.get("repo_url", "")

    # ── 1. Validar la URL ──
    validation_error = _validate_url(repo_url)
    if validation_error:
        return {
            "repo_path": "",
            "errors": [f"[clone] {validation_error}"],
        }

    repo_url = repo_url.strip()
    clone_path = _build_clone_path(repo_url)

    # ── 2. Limpiar directorio si ya existe ──
    #
    # ¿Por qué no reusar? Porque no sabemos si el repo cambió desde
    # la última vez. Un `git pull` sería más eficiente pero añade
    # complejidad (conflictos, estado sucio, etc.). Borrar y re-clonar
    # es más simple y determinista.
    if clone_path.exists():
        try:
            shutil.rmtree(clone_path)
        except OSError as exc:
            return {
                "repo_path": "",
                "errors": [
                    f"[clone] No se pudo limpiar el directorio existente "
                    f"'{clone_path}': {exc}"
                ],
            }

    # ── 3. Asegurar que el directorio padre existe ──
    clone_path.parent.mkdir(parents=True, exist_ok=True)

    # ── 4. Ejecutar git clone ──
    #
    # Flags:
    #   --depth 1        → Shallow clone (solo último commit)
    #   --single-branch  → Solo la rama por defecto (no todas)
    #
    # Ambos reducen dramáticamente el tiempo y espacio en disco.
    # Para un repo como django (~500MB full), el shallow clone es ~50MB.
    cmd = [
        "git",
        "clone",
        "--depth",
        "1",
        "--single-branch",
        repo_url,
        str(clone_path),
    ]

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,  # Captura stdout y stderr
            text=True,  # Decodifica a str (no bytes)
            timeout=CLONE_TIMEOUT_SECONDS,
            check=False,  # No lanzar excepción en returncode != 0
        )

        if result.returncode != 0:
            # Git falló — el stderr suele tener info útil
            # (e.g. "Repository not found", "Permission denied")
            stderr = result.stderr.strip()
            return {
                "repo_path": "",
                "errors": [
                    f"[clone] git clone falló (code {result.returncode}): {stderr}"
                ],
            }

    except subprocess.TimeoutExpired:
        # Limpieza parcial: si el clone se cortó a medias, el directorio
        # puede quedar en estado inconsistente.
        if clone_path.exists():
            shutil.rmtree(clone_path, ignore_errors=True)
        return {
            "repo_path": "",
            "errors": [
                f"[clone] Timeout después de {CLONE_TIMEOUT_SECONDS}s "
                f"clonando '{repo_url}'."
            ],
        }

    except FileNotFoundError:
        # `git` no está instalado en el sistema
        return {
            "repo_path": "",
            "errors": [
                "[clone] 'git' no encontrado en el sistema. "
                "Asegúrate de que Git está instalado y en el PATH."
            ],
        }

    # ── 5. Verificación final ──
    # Paranoico pero útil: verificar que el directorio realmente existe
    # y tiene contenido después del clone.
    if not clone_path.exists() or not any(clone_path.iterdir()):
        return {
            "repo_path": "",
            "errors": [
                f"[clone] El directorio '{clone_path}' está vacío después "
                f"del clone. Algo salió mal silenciosamente."
            ],
        }

    return {
        "repo_path": str(clone_path),
        "errors": [],  # Lista vacía — el reducer la concatena sin efecto
    }
