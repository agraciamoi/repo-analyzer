# repo-analyzer

Pipeline automático para analizar repositorios Python. Combina **parseo estático** (AST), **grafos de conocimiento** (NetworkX), **análisis semántico con LLM local** (Qwen3 vía Ollama) e **indexación vectorial** (ChromaDB) para producir informes detallados y permitir consultas en lenguaje natural sobre el código.

---

## ¿Qué hace?

Dado un repositorio (URL de Git o ruta local), el sistema:

1. **Clona** el código (si es remoto).
2. **Parsea** todos los `.py` con el módulo `ast` de Python: extrae módulos, clases (con herencia), funciones, métodos, imports y llamadas entre funciones (con resolución intra-módulo).
3. **Construye un grafo de conocimiento** con todas las entidades y sus relaciones (`CONTAINS`, `INHERITS_FROM`, `IMPORTS`, `CALLS`).
4. **Analiza semánticamente** cada módulo con un LLM local: obtiene resumen, responsabilidad, patrones de diseño y descripción por componente.
5. **Genera un informe** Markdown completo y exporta el análisis LLM en JSON.
6. **Indexa** el resultado en ChromaDB con embeddings locales para permitir búsqueda semántica posterior.
7. **Permite chatear** con el repositorio mediante un agente RAG (`query.py`) que combina búsqueda vectorial y consultas al grafo.

---

## Pipeline (LangGraph)

El flujo principal está orquestado con [LangGraph](https://github.com/langchain-ai/langgraph) y se compone de seis nodos secuenciales:

```
clone → parse → knowledge → analyze → report → index → END
```

Cada nodo es una función pura `(estado) → dict_parcial` que solo escribe los campos que le corresponden. Si un nodo falla, registra el error en `state["errors"]` y deja que el grafo decida si continuar o abortar (mediante *conditional edges*).

| Nodo | Función | Determinista |
|------|---------|--------------|
| `clone` | `git clone --depth 1` del repositorio remoto | ✓ |
| `parse` | AST → `ModuleInfo` con clases, funciones, calls resueltas | ✓ |
| `knowledge` | Construye `nx.MultiDiGraph` con entidades y relaciones | ✓ |
| `analyze` | LLM (Qwen3 vía Ollama) genera análisis semántico por módulo | ✗ |
| `report` | Compone informe Markdown + JSON exportado | ✓ |
| `index` | Chunks → embeddings (nomic-embed-text) → ChromaDB | ✗ (requiere Ollama) |

---

## Estructura del proyecto

```
repo-analyzer/
├── main.py             # Punto de entrada del pipeline
├── query.py            # Agente RAG interactivo (chat sobre el repo)
├── pyproject.toml      # Dependencias y configuración del paquete
├── src/
│   ├── graph.py        # Definición del grafo LangGraph
│   ├── state.py        # Modelos Pydantic + estado compartido
│   ├── nodes/          # Los seis nodos del pipeline
│   ├── tools/          # Visualización HTML interactiva del grafo
│   └── utils/          # (reservado para utilidades futuras)
├── tests/              # Tests + fake_repo de pruebas
└── reports/            # Informes generados (Markdown + JSON)
```

Cada subdirectorio de `src/` tiene su propio README con la explicación detallada de los ficheros que contiene.

---

## Instalación

Requisitos:
- **Python ≥ 3.11**
- **Git** instalado y en el `PATH`
- **[Ollama](https://ollama.com/)** corriendo en local, con los modelos descargados:

```powershell
ollama pull qwen3.5:9b
ollama pull nomic-embed-text
ollama serve
```

Instalación del paquete:

```powershell
pip install -e .
```

---

## Uso

### Pipeline completo

```powershell
# Repositorio local (por defecto: tests/fake_repo)
python main.py

# Cualquier directorio local
python main.py --local "C:\ruta\al\repo"

# Repositorio remoto (clona, analiza, indexa)
python main.py https://github.com/usuario/proyecto

# Solo parseo + grafo (sin LLM, mucho más rápido)
python main.py --no-llm

# Salida JSON (para consumo programático)
python main.py --json > result.json
```

### Chat RAG sobre un repo ya indexado

```powershell
# Por defecto: el fake_repo
python query.py

# Otro repo previamente indexado
python query.py --repo nombre_del_repo

# Solo búsqueda semántica (sin consultas al grafo)
python query.py --no-graph
```

### Consulta con interfaz gráfica
Se abre en http://localhost:7860. Tiene el chat + botón para abrir el grafo interactivo.
```powershell
python app.py
```


### Visualización del grafo de conocimiento

```powershell
python -m tools.visualize                       # fake_repo
python -m tools.visualize --local C:\ruta\repo  # repo arbitrario
```

Genera un HTML autocontenido con D3.js: nodos coloreados por tipo, filtros por relación, tooltip y búsqueda.

### Otros comandos para pruebas y generación de datos

```powershell
python main.py --no-llm              # solo parse + grafo, sin LLM ni indexación
python main.py --json 2>nul          # salida JSON limpia
python -m tools.visualize            # grafo D3.js interactivo
python -m tools.draw_pipeline        # diagrama PNG/HTML del pipeline LangGraph
python -m tools.draw_pipeline --html # alternativa HTML (sin internet)
```

---

## Variables de entorno

| Variable | Por defecto | Para qué sirve |
|----------|-------------|----------------|
| `ANALYZER_MODEL` | `qwen3.5:9b` | Modelo LLM usado por `analyze` |
| `EMBEDDING_MODEL` | `nomic-embed-text` | Modelo de embeddings para Chroma |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | URL de Ollama |
| `ANALYZER_TIMEOUT` | `180` | Timeout por módulo (segundos) |
| `ANALYZER_CACHE_DIR` | `~/.repo-analyzer/cache` | Caché de análisis LLM |
| `CHROMA_DIR` | `~/.repo-analyzer/chroma` | Persistencia del índice vectorial |
| `REPORTS_DIR` | `~/.repo-analyzer/reports` | Carpeta de informes |

El caché LLM se invalida automáticamente cuando cambia el código fuente, el modelo o la versión del prompt — por lo que re-ejecutar el pipeline sobre el mismo repo es prácticamente instantáneo.

---

## Tests

```powershell
pytest
```

La suite usa `tests/fake_repo`, un mini-proyecto Python de prueba con clases con herencia, llamadas resueltas, decoradores y patrones típicos para validar el comportamiento del parser y del grafo.
