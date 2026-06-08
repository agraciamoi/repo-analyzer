# `src/` — Núcleo del paquete `repo-analyzer`

Este directorio contiene la **lógica del pipeline**. Está organizado para que la responsabilidad de cada pieza esté lo más aislada posible: el grafo orquesta, el estado define los tipos, los nodos hacen el trabajo, y `tools/` aporta utilidades complementarias.

```
src/
├── graph.py     # Define y compila el pipeline LangGraph
├── state.py     # Modelos Pydantic y TypedDict del estado compartido
├── nodes/       # Implementación de cada paso del pipeline
├── tools/       # Visualización interactiva del grafo
└── utils/       # Reservado para utilidades transversales futuras
```

---

## Visión general

El paquete sigue una arquitectura **declarativa + funcional**:

- **Declarativa**: el pipeline se describe en `graph.py` como un grafo de nodos y aristas (no como una lista imperativa de pasos). LangGraph se encarga de ejecutarlo, gestionar el estado y aplicar los *reducers* de cada campo.
- **Funcional**: cada nodo es una función pura `(state) → dict_parcial`. No muta el estado directamente; devuelve solo los campos que modifica. Esto hace cada nodo trivialmente testeable de forma aislada.
- **Tipada**: los datos extraídos del código (módulos, clases, funciones, llamadas) se modelan con `pydantic.BaseModel(frozen=True)` — inmutables y validables.

---

## Ficheros

### [`graph.py`](graph.py)

Define el pipeline LangGraph completo. Es **muy corto a propósito**: solo describe el grafo (nodos + aristas), sin lógica de negocio.

- **`build_graph()`**: registra los seis nodos (`clone`, `parse`, `knowledge`, `analyze`, `report`, `index`), define el punto de entrada (`clone`) y conecta los nodos con `add_edge`.
- **Aristas condicionales**: `_after_clone_router` y `_after_parse_router` deciden si seguir o abortar (`END`). Si `clone` falla y deja `repo_path=""`, el grafo termina sin ejecutar el resto. Lo mismo si `parse` no encuentra módulos.

Esta separación entre *flujo* y *trabajo* permite añadir/quitar pasos editando un único fichero.

### [`state.py`](state.py)

Define **dos capas de tipos**:

#### 1. Modelos de datos (Pydantic, `frozen=True`)

Estructuras inmutables que representan lo que el parser extrae del código:

| Modelo | Qué representa |
|--------|----------------|
| `CallInfo` | Una llamada a función dentro del cuerpo de otra (con `resolved` si se pudo resolver intra-módulo) |
| `ArgumentInfo` | Un argumento de función (nombre, tipo, valor por defecto) |
| `FunctionInfo` | Una función o método: firma, decoradores, docstring y lista de `calls` |
| `ClassInfo` | Una clase: bases, decoradores, docstring y lista de métodos |
| `ImportInfo` | Un `import X` o `from X import Y` (uno por nombre importado, preserva alias) |
| `ModuleInfo` | El archivo `.py` completo: imports, clases, funciones top-level, LOC |

Y para el análisis LLM:

| Modelo | Qué representa |
|--------|----------------|
| `ComponentAnalysis` | Análisis de UNA clase o función (propósito + patrones detectados) |
| `ModuleAnalysis` | Análisis completo de UN módulo: resumen, responsabilidad, patrones, lista de `components` y relaciones clave |

`ModuleAnalysis.model_json_schema()` se pasa a Ollama (parámetro `format`) para forzar **structured output**: el LLM está obligado a devolver JSON conforme al schema, evitando parseo de texto libre.

#### 2. Estado del grafo (`PipelineState`)

Un `TypedDict` con los campos que se acumulan a lo largo del pipeline:

```python
class PipelineState(TypedDict, total=False):
    repo_url: str                                                          # Entrada del usuario
    repo_path: str                                                         # Dónde se clona
    modules_analysis: Annotated[list[ModuleInfo], operator.add]            # Parser AST acumulativo
    knowledge_graph: Any                                                   # nx.MultiDiGraph
    modules_llm_analysis: Annotated[list[ModuleAnalysis], operator.add]    # LLM
    report_path: str                                                       # Ruta al .md
    report_content: str                                                    # Contenido del informe
    index_path: str                                                        # Ruta al Chroma
    errors: Annotated[list[str], operator.add]                             # Errores acumulados
```

Las anotaciones `Annotated[list[...], operator.add]` actúan como **reducers** para LangGraph: cuando dos nodos devuelven valores para `errors`, en vez de sobreescribirse, las listas se concatenan. Por eso cada nodo puede limitarse a devolver `{"errors": [...]}` sin preocuparse de los errores anteriores.

---

## Subpaquetes

| Subpaquete | Responsabilidad |
|------------|-----------------|
| [`nodes/`](nodes/) | Implementación de los seis nodos del pipeline (uno por fichero) |
| [`tools/`](tools/) | Utilidades autónomas que reutilizan las piezas del pipeline. De momento contiene la visualización HTML del grafo |
| [`utils/`](utils/) | Vacío — placeholder para utilidades transversales futuras |

Cada subpaquete tiene su propio README explicando los ficheros que contiene.

---

## Cómo encajan las piezas

Diagrama mental del flujo de datos:

```
                         repo_url
                            │
                            ▼
                   ┌────────────────┐
                   │  clone_repo    │  (nodes/clone.py)
                   └────┬───────────┘
                        │ repo_path
                        ▼
                   ┌────────────────┐
                   │  parse_repo    │  (nodes/parse.py)
                   └────┬───────────┘
                        │ list[ModuleInfo]
                        ▼
                ┌──────────────────────┐
                │ build_knowledge_graph│  (nodes/knowledge.py)
                └────┬─────────────────┘
                     │ nx.MultiDiGraph
                     ▼
                ┌────────────────┐
                │ analyze_modules│  (nodes/analyze.py — LLM)
                └────┬───────────┘
                     │ list[ModuleAnalysis]
                     ▼
                ┌────────────────┐
                │ generate_report│  (nodes/report.py)
                └────┬───────────┘
                     │ report_path
                     ▼
                ┌────────────────┐
                │ index_repository│  (nodes/index.py — embeddings + Chroma)
                └────┬───────────┘
                     │ index_path
                     ▼
                    END
```

Todos los nodos comparten el mismo `PipelineState`. Lo único que cambia entre ellos es **qué leen** y **qué escriben**.
