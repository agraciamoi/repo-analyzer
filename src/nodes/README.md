# `src/nodes/` — Nodos del pipeline LangGraph

Cada fichero de este directorio implementa **uno de los seis pasos** del pipeline. Todos siguen exactamente la misma firma:

```python
def nombre_del_nodo(state: PipelineState) -> dict[str, Any]:
    # Lee state["…"]
    # Hace su trabajo
    # Devuelve un dict PARCIAL con los campos que escribe
```

Reglas comunes:

- **No mutan el estado**. Devuelven solo los campos modificados.
- **Nunca lanzan excepciones al exterior**. Si algo falla, capturan el error y lo añaden a `state["errors"]`. El reducer `operator.add` lo concatena con los errores previos.
- **Son testeables aisladamente**: como reciben un dict y devuelven otro, basta con pasarles un estado mínimo.

```
nodes/
├── clone.py       # 1️⃣  Clona el repo Git
├── parse.py       # 2️⃣  Parsea AST → ModuleInfo
├── knowledge.py   # 3️⃣  Construye el grafo NetworkX
├── analyze.py     # 4️⃣  Análisis semántico con LLM
├── report.py      # 5️⃣  Genera el informe Markdown
└── index.py       # 6️⃣  Indexa en ChromaDB para RAG
```

---

## 1️⃣ [`clone.py`](clone.py) — Clonado del repositorio

**Lee**: `repo_url` · **Escribe**: `repo_path`, `errors`

Clona repositorios Git remotos a un directorio temporal en `tempfile.gettempdir()/langgraph_repos/`.

### Decisiones de diseño

- **Validación de URL con regex**: solo se aceptan URLs HTTPS (`https://github.com/user/repo`) o SSH (`git@github.com:user/repo`). Esto evita que alguien pase una ruta local del estilo `/etc/passwd` por error o malicia.
- **Path determinista**: `_build_clone_path()` genera el directorio destino combinando `user_repo` (legible) con un hash MD5 corto (unicidad). Re-ejecutar con la misma URL apunta siempre al mismo path.
- **Limpieza antes de clonar**: si el directorio destino ya existe, se borra (`shutil.rmtree`). Evita conflictos con clones parciales o repos sucios. Más simple y determinista que un `git pull`.
- **Shallow clone**: `git clone --depth 1 --single-branch` descarga solo el último commit de la rama por defecto. Reduce drásticamente tiempo y disco (un repo de ~500 MB se queda en ~50 MB) — para análisis estático no se necesita historial.
- **Timeout de 120 s**: si el `git clone` no termina, se cancela y se limpia parcialmente.

### Errores manejados

- URL inválida o vacía
- Directorio existente que no se puede borrar
- `git` no instalado en el `PATH` (`FileNotFoundError`)
- Timeout
- `git clone` con código de retorno ≠ 0 (devuelve `stderr` de Git)
- Directorio vacío tras el clone (caso patológico)

---

## 2️⃣ [`parse.py`](parse.py) — Parseo del código (`ast`)

**Lee**: `repo_path` · **Escribe**: `modules_analysis`, `errors`

El nodo más denso del pipeline determinista. Recorre todos los `.py` del repositorio y extrae su estructura completa.

### Filtrado de directorios

`SKIP_DIRS_EXACT` y `SKIP_DIRS_SUFFIXES` excluyen directorios típicos no relevantes: `__pycache__`, `.git`, `venv`, `node_modules`, `.tox`, `dist`, `*.egg-info`, etc.

### Arquitectura de dos pasadas sobre el AST

Para resolver llamadas correctamente (Nivel B — *intra-módulo con herencia*), no basta con un único recorrido lineal:

#### Pasada 1: `_build_symbol_table(tree)`

Construye un índice del módulo:

```python
{
    "functions": {"helper", "main"},          # funciones top-level
    "classes": {
        "User": {"methods": {"__init__", "_validate"}, "bases": []},
        "Admin": {"methods": {"grant"}, "bases": ["User"]},
    },
}
```

Necesario porque una función A puede llamar a una función B definida más abajo en el mismo archivo.

#### Pasada 2: `_ModuleVisitor` con la tabla disponible

Extrae imports, clases, funciones, métodos. Para cada función, recoge sus llamadas con `_extract_calls()`, que usa `_resolve_call()` para intentar resolver cada `ast.Call`.

### Resolución de llamadas (Nivel B)

`_resolve_call()` cubre estos casos:

| Llamada | Resuelta como |
|---------|---------------|
| `helper()` | `"helper"` (si `helper` está en el módulo) |
| `User()` | `"User"` (constructor de clase del módulo) |
| `self.method()` | `"DefiningClass.method"` (con herencia intra-módulo) |
| `cls.method()` | igual que `self.method()` |
| `OtherClass.method()` | `"OtherClass.method"` (referencia explícita) |
| `obj.method()` | `""` (no se puede inferir el tipo de `obj`) |
| `other_module.func()` | `""` (cross-module — Nivel C, no implementado) |
| `super().method()` | `""` (formas sintácticas complejas) |

`_get_all_methods()` recorre la cadena de herencia (con detección de ciclos) para incluir métodos heredados de bases del mismo módulo.

`_find_defining_class()` localiza la clase que **realmente define** un método, para que la arista `CALLS` apunte a la clase correcta (e.g. `Admin._validate` → `User._validate` si `Admin` no lo sobreescribe).

### Helpers AST → strings

- `_unparse_node()`: convierte cualquier nodo AST a Python como string usando `ast.unparse()` (con fallback a `repr` por si falla).
- `_extract_decorator_names()`: lista de decoradores como strings.
- `_extract_arguments()`: extrae args posicionales, kwonly, `*args`, `**kwargs` con sus anotaciones y valores por defecto. Maneja el truco de que `args.defaults` se alinea por la derecha con `args.args`.

### `_CallCollector`

Sub-visitor que recoge nodos `ast.Call` **dentro del cuerpo de una función**, sin descender en `def`/`class` anidados (sus llamadas pertenecen a esas entidades, no a la función externa).

### Manejo de errores

- `OSError` al leer el fichero → error registrado, archivo saltado.
- `SyntaxError` → error con línea concreta.
- Cualquier otra excepción → captura genérica para no romper el pipeline.

---

## 3️⃣ [`knowledge.py`](knowledge.py) — Grafo de conocimiento (NetworkX)

**Lee**: `modules_analysis` · **Escribe**: `knowledge_graph`, `errors`

Toma los `ModuleInfo` y construye un `nx.MultiDiGraph` con todas las entidades y relaciones.

### ¿Por qué `MultiDiGraph` y no `DiGraph`?

Un `MultiDiGraph` permite **múltiples aristas entre los mismos nodos**:
- Un módulo puede importar varios símbolos del mismo módulo (N aristas `IMPORTS`).
- Una función puede llamar a otra varias veces (N aristas `CALLS`).
- Pueden coexistir distintos tipos de relación entre el mismo par.

Un `DiGraph` simple perdería esa información.

### Convención de IDs

| Tipo | ID |
|------|-----|
| Módulo | `module:src/core/models.py` |
| Clase | `class:src/core/models.py::User` |
| Función top-level | `func:src/core/models.py::helper` |
| Método | `func:src/core/models.py::User.create_user` |
| Externo | `ext:os.path`, `ext:pydantic.BaseModel` |

El separador `::` se elige porque no choca con paths de archivo ni con identificadores Python.

### Tipos de arista

| Relación | Origen → Destino |
|----------|------------------|
| `CONTAINS` | Module → Class, Module → Function, Class → Method |
| `INHERITS_FROM` | Class → Class (puede apuntar a un nodo externo) |
| `IMPORTS` | Module → ExternalModule (una arista por símbolo importado) |
| `CALLS` | Function/Method → Function/Method (solo si `resolved != ""`) |

### Orden de construcción (importa)

`build_knowledge_graph()` ejecuta cuatro pasos en este orden estricto:

1. **Nodos + `CONTAINS`** (`_add_module_nodes`): añade módulo, clases (con sus métodos), funciones top-level y las aristas `CONTAINS` que los conectan.
2. **`INHERITS_FROM`** (`_add_inheritance_edges`): para cada clase, mira sus `bases`. Si la base es una clase del repo (resuelta con `class_ids_by_name`), conecta a ese nodo; si no, crea un nodo externo `ext:`.
3. **`IMPORTS`** (`_add_import_edges`): una arista por cada nombre importado. Los targets se crean como nodos `external` si no existen.
4. **`CALLS`** (`_add_call_edges`): solo aristas para llamadas con `call.resolved != ""`. Las no resueltas se descartan para evitar aristas rotas (siguen disponibles en `ModuleInfo` para análisis posterior).

### Limitación documentada

Si dos clases del mismo nombre existen en módulos distintos, el índice `class_ids_by_name` solo guarda la última — limitación aceptable para Nivel B.

---

## 4️⃣ [`analyze.py`](analyze.py) — Análisis semántico con LLM

**Lee**: `modules_analysis`, `repo_path` · **Escribe**: `modules_llm_analysis`, `errors`

Para cada módulo, llama al LLM (Qwen3 vía Ollama) y obtiene un `ModuleAnalysis` con resumen, responsabilidad, patrones y descripción por componente.

### Enfoque híbrido

**Una llamada por módulo**, pero pidiendo detalle por componente en el campo `components`. Maximiza información por llamada sin multiplicar requests.

### Structured output

El parámetro `format` de la API de Ollama recibe el JSON Schema de `ModuleAnalysis`:

```python
schema = ModuleAnalysis.model_json_schema()
payload = {"format": schema, ...}
```

Esto **fuerza al modelo** a devolver JSON conforme al schema. Tras recibir la respuesta:
1. Se limpian posibles tags `<think>...</think>` (modo *thinking* de Qwen3).
2. Se parsea con `json.loads`.
3. Se valida con Pydantic (`ModuleAnalysis(**raw_result)`).

Si Pydantic falla, el módulo se marca como error y el pipeline continúa con el siguiente.

### Caché en disco

Cada análisis se cachea en `~/.repo-analyzer/cache/{key}.json` donde la clave es:

```python
sha256(source_code | model_name | PROMPT_VERSION)[:16]
```

Cualquier cambio en el código, en el modelo (`qwen3.5:9b` → `qwen3:32b`) o en el prompt (incrementando `PROMPT_VERSION`) invalida la entrada y fuerza re-análisis. Re-ejecutar el pipeline sobre el mismo repo es prácticamente instantáneo.

### Construcción del prompt

`_build_user_prompt()` da al LLM **dos fuentes complementarias**:

1. **Código fuente raw**: para que pueda leer la lógica, comentarios y constantes (truncado a 300 líneas si es muy largo).
2. **`ModuleInfo` serializado como JSON**: estructura ya extraída (clases, métodos, imports, decoradores). Le ahorra al modelo "descubrir" la estructura y le permite centrarse en la semántica.

Las `calls` se eliminan del JSON antes de enviarlo (no aportan al análisis semántico y harían el prompt más largo).

### Filtrado de módulos triviales

Los archivos con `loc == 0` o sin clases/funciones/docstring se omiten (típicos `__init__.py` vacíos). No tiene sentido gastar una llamada al LLM para analizar un archivo en blanco.

### Manejo de errores

- **Ollama no responde** (`ConnectError`): se aborta el bucle y se omiten los módulos restantes (ahorra tiempo).
- **Timeout** (`TimeoutException`): error registrado, módulo saltado.
- **JSON inválido**: error registrado, módulo saltado.
- **Pydantic validation error**: error registrado, módulo saltado.

### Variables de entorno

| Variable | Por defecto |
|----------|-------------|
| `ANALYZER_MODEL` | `qwen3.5:9b` |
| `OLLAMA_BASE_URL` | `http://localhost:11434` |
| `ANALYZER_TIMEOUT` | `180` |
| `ANALYZER_CACHE_DIR` | `~/.repo-analyzer/cache` |

---

## 5️⃣ [`report.py`](report.py) — Generación de informes

**Lee**: `modules_analysis`, `knowledge_graph`, `modules_llm_analysis`, `errors`, `repo_path`
**Escribe**: `report_path`, `report_content`, `errors`

Genera **dos archivos** en `~/.repo-analyzer/reports/` (o `REPORTS_DIR`):

1. **`{repo}_{timestamp}.md`** — Informe Markdown completo.
2. **`{repo}_{timestamp}_llm_analysis.json`** — Exportación íntegra del análisis LLM en JSON.

### Secciones del informe

Cada sección está implementada como `_section_*()`. `_compose_report()` las concatena saltando las vacías.

| Función | Sección |
|---------|---------|
| `_section_header` | Título + timestamp + tabla de métricas (LOC, clases, funciones, métodos, nodos del grafo) |
| `_section_structure` | Árbol visual de archivos con LOC por archivo |
| `_section_dependencies` | Tabla de tipos de relación del grafo + listas de dependencias externas e imports relativos |
| `_section_modules` | Detalle por módulo: docstring, resumen LLM, clases con propósito, funciones con propósito |
| `_section_llm_analysis` | Sección **dedicada** al análisis LLM, presentado de forma autónoma con todos los campos |
| `_section_inheritance` | Listado de jerarquía de clases (cada clase con sus bases y archivo) |
| `_section_errors` | Lista de errores acumulados durante el pipeline |

### Diseño: determinista con enriquecimiento LLM

El informe se genera **siempre**, con o sin análisis LLM. Si `modules_llm_analysis` está vacío, las secciones que dependen del LLM se omiten silenciosamente (`return ""`). Si está disponible:

- En `_section_modules` se inyecta el resumen, responsabilidad, patrones y propósito por componente.
- Se añade `_section_llm_analysis` completo.

Esto desacopla parser y LLM: el parser determinista funciona aunque Ollama no esté disponible, y el LLM enriquece cuando lo está.

### Exportación JSON

`_export_llm_json()` guarda la lista completa de `ModuleAnalysis` (sin pérdida de información) en un JSON adjunto al informe. Útil para:

- Reutilizar el análisis para RAG sin re-llamar al LLM.
- Importar en dashboards o herramientas externas.
- Comparar análisis entre versiones del repositorio.

---

## 6️⃣ [`index.py`](index.py) — Indexación RAG (ChromaDB + embeddings)

**Lee**: `modules_analysis`, `modules_llm_analysis`, `repo_path` · **Escribe**: `index_path`, `errors`

Indexa el repositorio en una base de datos vectorial **ChromaDB** persistida en disco, para permitir búsqueda semántica posterior (`query.py`).

### Embeddings locales

`OllamaEmbeddingFunction` implementa `chromadb.EmbeddingFunction`. Llama al endpoint `/api/embed` de Ollama con el modelo `nomic-embed-text` (768 dimensiones, hasta 8192 tokens por texto). 100 % local, sin claves de API.

### Estrategia de chunking

`_build_chunks()` produce **tres tipos de chunk** por módulo, en texto plano diseñado para búsqueda semántica (no código raw, que sería ruidoso):

| Tipo | Contenido |
|------|-----------|
| **Módulo** | filepath + docstring + resumen/responsabilidad/patrones del LLM + listado de clases y funciones + LOC |
| **Clase** | nombre + bases + docstring + decoradores + firmas de métodos + propósito LLM |
| **Función** | nombre + firma completa (con tipos y defaults) + docstring + decoradores + propósito LLM |

Cada chunk lleva metadata (`filepath`, `kind`, `name`, `lineno`) para que las respuestas RAG puedan **citar la fuente exacta**.

### Persistencia

```
~/.repo-analyzer/chroma/{repo_name}/
```

Si la colección `repo_chunks` ya existe se borra y se recrea (re-indexación limpia). Esto es intencional: el pipeline re-analiza todo el repo en cada ejecución, así que el índice debe ser coherente.

### Inserción por lotes

Chroma tiene límites de tamaño por *batch*, así que se insertan documentos en grupos de 50 con `collection.add()`.

### Variables de entorno

| Variable | Por defecto |
|----------|-------------|
| `EMBEDDING_MODEL` | `nomic-embed-text` |
| `OLLAMA_BASE_URL` | `http://localhost:11434` |
| `CHROMA_DIR` | `~/.repo-analyzer/chroma` |

---

## Resumen del flujo de datos

```
clone     ─→ repo_path
parse     ─→ modules_analysis      (list[ModuleInfo])
knowledge ─→ knowledge_graph       (nx.MultiDiGraph)
analyze   ─→ modules_llm_analysis  (list[ModuleAnalysis])
report    ─→ report_path           (Markdown + JSON)
index     ─→ index_path            (Chroma persistido)
```

Cada nodo solo escribe sus campos. Los `errors` se acumulan transversalmente.
