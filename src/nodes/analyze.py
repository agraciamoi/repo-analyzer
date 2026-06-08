"""
nodes/analyze.py — Nodo de análisis semántico con LLM (Qwen3 vía Ollama).

RESPONSABILIDAD
──────────────
Para cada ModuleInfo producido por el parser, envía al LLM:
  - El código fuente raw del archivo
  - El ModuleInfo serializado como contexto estructurado
Y le pide un análisis semántico: qué hace el módulo, qué responsabilidad
tiene, qué patrones usa, con detalle por cada clase y función.

ENFOQUE HÍBRIDO
──────────────
Una llamada al LLM por módulo, pero pidiendo detalle por componente.
Esto maximiza la información por llamada sin multiplicar el número
de requests. Para el fixture TaskFlow (~38 archivos), son ~38 llamadas.

STRUCTURED OUTPUT
─────────────────
Usamos el parámetro `format` de la API de Ollama para forzar al modelo
a devolver JSON conforme al schema de ModuleAnalysis. Esto evita tener
que parsear texto libre y garantiza que la respuesta sea validable con
Pydantic. El schema se genera automáticamente con .model_json_schema().

CACHÉ EN DISCO
──────────────
Cada análisis se cachea en disco indexado por:
  hash(código_fuente + nombre_modelo + versión_prompt)
Así, si un archivo no ha cambiado y el modelo/prompt son los mismos,
se reutiliza el análisis anterior sin llamar al LLM. Esto es crucial
para desarrollo iterativo y para re-ejecuciones parciales.

QWEN3 — NOTAS ESPECÍFICAS
──────────────────────────
Qwen3 tiene un modo "thinking" que emite tokens <think>...</think>
antes de la respuesta. Con structured output (format=json_schema),
Ollama gestiona esto internamente. Añadimos `/no_think` al final
del prompt como indicación adicional para Qwen3.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx

from state import (
    ModuleAnalysis,
    ModuleInfo,
    PipelineState,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# Configuración (sobreescribible con variables de entorno)
# ─────────────────────────────────────────────────────────────

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
DEFAULT_MODEL = os.environ.get("ANALYZER_MODEL", "qwen3.5:9b")
REQUEST_TIMEOUT = int(os.environ.get("ANALYZER_TIMEOUT", "180"))  # segundos

# Versión del prompt — cambiar esto invalida toda la caché.
# Incrementar cada vez que se modifique el prompt de forma significativa.
PROMPT_VERSION = "v2"

# Directorio de caché
CACHE_DIR = Path(
    os.environ.get(
        "ANALYZER_CACHE_DIR",
        str(Path.home() / ".repo-analyzer" / "cache"),
    )
)


# ─────────────────────────────────────────────────────────────
# Caché en disco
# ─────────────────────────────────────────────────────────────


def _cache_key(source: str, model: str) -> str:
    """
    Genera una clave de caché determinista.

    La clave depende de:
      - El código fuente del archivo (si cambia una línea, se re-analiza)
      - El nombre del modelo (si cambias de qwen3:8b a :32b, se re-analiza)
      - La versión del prompt (si cambias el prompt, se re-analiza)
    """
    content = f"{source}|{model}|{PROMPT_VERSION}"
    return hashlib.sha256(content.encode()).hexdigest()[:16]


def _cache_get(key: str) -> ModuleAnalysis | None:
    """Lee un análisis cacheado del disco, o None si no existe."""
    cache_file = CACHE_DIR / f"{key}.json"
    if not cache_file.exists():
        return None
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        return ModuleAnalysis(**data)
    except Exception as exc:
        logger.warning(f"Caché corrupta para {key}: {exc}")
        cache_file.unlink(missing_ok=True)
        return None


def _cache_set(key: str, analysis: ModuleAnalysis) -> None:
    """Guarda un análisis en disco."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{key}.json"
    try:
        cache_file.write_text(
            analysis.model_dump_json(indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning(f"No se pudo escribir caché {key}: {exc}")


# ─────────────────────────────────────────────────────────────
# Construcción del prompt
# ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
Eres un analista experto en código Python. Tu trabajo es analizar módulos \
Python y producir descripciones estructuradas y precisas sobre su propósito, \
arquitectura y patrones de diseño.

Reglas:
- Sé conciso pero preciso. Cada descripción debe tener 1-2 frases.
- Céntrate en QUÉ hace el código y POR QUÉ, no en CÓMO (nada de narración línea a línea).
- Detecta patrones reales (Repository, Factory, Middleware, Decorator, etc.), \
  no inventes patrones que no estén presentes.
- Para las relaciones, céntrate en dependencias y colaboraciones con otros \
  módulos del mismo proyecto, no con librerías externas.
- Responde SIEMPRE en español.
- Responde SOLO con JSON válido conforme al schema proporcionado.\
"""


def _build_user_prompt(module: ModuleInfo, source: str) -> str:
    """
    Construye el prompt del usuario con el contexto del módulo.

    Le damos al LLM DOS fuentes de información complementarias:

    1. CÓDIGO FUENTE RAW — El LLM puede leer la lógica, los comentarios,
       las constantes, los cuerpos de las funciones. Esto le da el "qué
       hace realmente" que el ModuleInfo no captura.

    2. MODULEINFO SERIALIZADO — La estructura ya extraída por el parser:
       clases con sus bases, métodos con sus firmas, imports con alias.
       Esto le ahorra al LLM tener que "descubrir" la estructura y le
       permite centrarse en la semántica.

    Si el código es muy largo (>300 líneas), truncamos el raw pero
    mantenemos el ModuleInfo completo, que es más denso.
    """
    # Truncar código largo para no saturar el contexto
    source_lines = source.splitlines()
    if len(source_lines) > 300:
        truncated = "\n".join(source_lines[:300])
        source_display = (
            f"{truncated}\n\n# ... (truncated, {len(source_lines)} total lines)"
        )
    else:
        source_display = source

    # Serializar ModuleInfo sin calls (no aportan al análisis semántico)
    module_dict = module.model_dump()
    for cls in module_dict.get("classes", []):
        for method in cls.get("methods", []):
            method.pop("calls", None)
    for func in module_dict.get("functions", []):
        func.pop("calls", None)

    module_json = json.dumps(module_dict, indent=2, ensure_ascii=False)

    return f"""\
Analiza este módulo Python.

## Archivo: {module.filepath}

### Código fuente:
```python
{source_display}
```

### Estructura parseada (del AST):
```json
{module_json}
```

Proporciona un análisis completo siguiendo el schema JSON. Incluye una entrada \
en "components" por cada clase y cada función top-level listada en la estructura \
parseada. Responde en español. /no_think"""


# ─────────────────────────────────────────────────────────────
# Cliente Ollama
# ─────────────────────────────────────────────────────────────


def _strip_think_tags(text: str) -> str:
    """
    Elimina tokens <think>...</think> de Qwen3.

    Cuando se usa structured output, Ollama debería gestionar esto.
    Pero por seguridad, limpiamos por si algún token se cuela.
    """
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def _call_ollama(
    prompt: str,
    model: str,
    response_schema: dict,
) -> dict[str, Any]:
    """
    Llama a la API de Ollama y retorna el JSON parseado.

    Usa el parámetro `format` de Ollama para forzar structured output.
    El modelo está obligado a devolver JSON conforme al schema.

    Raises:
        RuntimeError: si Ollama no responde, el modelo no existe, etc.
    """
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "format": response_schema,
        "stream": False,
        "options": {
            "temperature": 0.2,  # Bajo para análisis factual
            "num_ctx": 16384,  # Contexto amplio para archivos grandes
        },
    }

    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT) as client:
            response = client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json=payload,
            )
            response.raise_for_status()
    except httpx.ConnectError:
        raise RuntimeError(
            f"No se pudo conectar a Ollama en {OLLAMA_BASE_URL}. "
            f"¿Está Ollama ejecutándose? Inicia con: ollama serve"
        )
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            f"Ollama respondió con error {exc.response.status_code}: "
            f"{exc.response.text[:200]}"
        )
    except httpx.TimeoutException:
        raise RuntimeError(
            f"Timeout ({REQUEST_TIMEOUT}s) esperando respuesta de Ollama. "
            f"El modelo puede ser demasiado grande o el archivo muy largo."
        )

    data = response.json()
    content = data.get("message", {}).get("content", "")

    # Limpieza por si Qwen3 emite tags de pensamiento
    content = _strip_think_tags(content)

    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Ollama devolvió JSON inválido: {exc}. "
            f"Primeros 200 chars: {content[:200]}"
        )


# ─────────────────────────────────────────────────────────────
# Análisis de un módulo individual
# ─────────────────────────────────────────────────────────────


def _analyze_single_module(
    module: ModuleInfo,
    source: str,
    model: str,
) -> ModuleAnalysis:
    """
    Analiza un módulo: revisa caché → si no está, llama al LLM → cachea.
    """
    # ── Caché ──
    key = _cache_key(source, model)
    cached = _cache_get(key)
    if cached is not None:
        logger.info(f"  ✓ {module.filepath} (caché)")
        return cached

    # ── Llamada al LLM ──
    logger.info(f"  ⏳ {module.filepath} (llamando a {model}...)")
    start = time.time()

    prompt = _build_user_prompt(module, source)
    schema = ModuleAnalysis.model_json_schema()
    raw_result = _call_ollama(prompt, model, schema)

    # Inyectar filepath por si el LLM lo omite o lo cambia
    raw_result["filepath"] = module.filepath

    # Validar con Pydantic
    analysis = ModuleAnalysis(**raw_result)

    elapsed = time.time() - start
    logger.info(f"  ✓ {module.filepath} ({elapsed:.1f}s)")

    # ── Guardar en caché ──
    _cache_set(key, analysis)

    return analysis


# ─────────────────────────────────────────────────────────────
# Nodo principal
# ─────────────────────────────────────────────────────────────


def analyze_modules(state: PipelineState) -> dict[str, Any]:
    """
    Nodo LangGraph: analiza todos los módulos con el LLM.

    Lee:
        state["modules_analysis"]  — los ModuleInfo del parser
        state["repo_path"]         — para leer el código fuente
    Escribe:
        state["modules_llm_analysis"] — lista de ModuleAnalysis

    CONFIGURACIÓN via variables de entorno:
      ANALYZER_MODEL      — nombre del modelo (default: qwen3.5:9b)
      OLLAMA_BASE_URL     — URL de Ollama (default: http://localhost:11434)
      ANALYZER_TIMEOUT    — timeout por request en segundos (default: 180)
      ANALYZER_CACHE_DIR  — directorio de caché (default: ~/.repo-analyzer/cache)

    MANEJO DE ERRORES:
      Si Ollama no está corriendo, se detecta en el primer módulo y se
      aborta sin intentar los demás. Si falla un módulo específico
      (timeout, JSON inválido), ese módulo se salta y se sigue.
    """
    modules: list[ModuleInfo] = state.get("modules_analysis", [])
    repo_path = state.get("repo_path", "")
    model = os.environ.get("ANALYZER_MODEL", DEFAULT_MODEL)

    if not modules:
        return {
            "modules_llm_analysis": [],
            "errors": ["[analyze] No hay módulos para analizar."],
        }

    if not repo_path:
        return {
            "modules_llm_analysis": [],
            "errors": ["[analyze] repo_path vacío."],
        }

    repo_root = Path(repo_path)

    # Filtrar módulos triviales (archivos vacíos o solo __init__.py)
    significant_modules = [
        m for m in modules if m.loc > 0 and (m.classes or m.functions or m.docstring)
    ]

    logger.info(
        f"Analizando {len(significant_modules)} módulos con {model} "
        f"({len(modules) - len(significant_modules)} triviales omitidos)..."
    )

    analyses: list[ModuleAnalysis] = []
    errors: list[str] = []
    ollama_down = False

    for module in significant_modules:
        if ollama_down:
            break

        filepath = repo_root / module.filepath
        try:
            source = filepath.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            errors.append(f"[analyze] No se pudo leer '{module.filepath}': {exc}")
            continue

        try:
            analysis = _analyze_single_module(module, source, model)
            analyses.append(analysis)
        except RuntimeError as exc:
            error_msg = str(exc)
            if "No se pudo conectar" in error_msg:
                errors.append(f"[analyze] {error_msg}")
                ollama_down = True
            else:
                errors.append(f"[analyze] Error en '{module.filepath}': {error_msg}")

    logger.info(
        f"Análisis completado: {len(analyses)} OK, {len(errors)} errores"
        f"{' (Ollama no disponible)' if ollama_down else ''}."
    )

    return {
        "modules_llm_analysis": analyses,
        "errors": errors,
    }
