# `src/tools/` — Utilidades autónomas

Este directorio contiene **herramientas que reutilizan piezas del pipeline** pero se ejecutan de forma independiente, sin pasar por LangGraph. La diferencia conceptual con `nodes/` es:

| `nodes/` | `tools/` |
|----------|----------|
| Forman parte del pipeline LangGraph | Se ejecutan como CLI autónomos |
| Reciben/devuelven `PipelineState` | Reciben argumentos y producen ficheros |
| Orquestados por `graph.py` | Orquestados por su propio `main()` |

```
tools/
└── visualize.py    # Visualización HTML interactiva del grafo
```

---

## [`visualize.py`](visualize.py) — Visualización del grafo

Genera un **archivo HTML autocontenido** con una visualización interactiva del grafo de conocimiento del repositorio. El HTML incluye D3.js (cargado desde CDN) y todos los datos embebidos como JSON.

### Uso

```powershell
# Visualizar el fake_repo (por defecto)
python -m tools.visualize

# Repositorio local arbitrario
python -m tools.visualize --local C:\ruta\al\repo

# Custom: fichero de salida + no abrir el navegador
python -m tools.visualize --local C:\ruta --output mi_grafo.html --no-open
```

Por defecto el HTML se guarda en `~/.repo-analyzer/reports/{repo_name}_graph.html` y se abre automáticamente con `webbrowser.open`.

### Cómo funciona

`generate_visualization()` ejecuta una versión "ligera" del pipeline:

1. Llama directamente a `parse_repo()` de [`nodes/parse.py`](../nodes/parse.py).
2. Llama a `build_knowledge_graph()` de [`nodes/knowledge.py`](../nodes/knowledge.py).
3. Convierte el `nx.MultiDiGraph` a un dict serializable con `_graph_to_json()`.
4. Inyecta ese dict como variable JS en una plantilla HTML con `_generate_html()`.
5. Escribe el archivo y abre el navegador.

**No usa Ollama** — solo las dos fases deterministas del pipeline. Por eso es rápido y siempre funciona, incluso sin LLM disponible.

### Estructura del HTML generado

- **Layout force-directed** con `d3.forceSimulation`:
  - `forceLink` con `distance` variable según relación (`CONTAINS` corto, `IMPORTS` largo).
  - `forceManyBody` con repulsión más débil para nodos externos.
  - `forceCollide` para evitar solapamientos.
- **Colores por tipo de nodo**: módulo (gris), clase (violeta), función (verde oscuro), método (verde claro), externo (gris con borde discontinuo).
- **Colores por tipo de arista**: `CONTAINS` (gris tenue), `INHERITS_FROM` (azul, dasharray), `CALLS` (naranja), `IMPORTS` (verde oliva).
- **Interactividad**:
  - Zoom y *pan* con la rueda del ratón / arrastre del fondo.
  - Drag de nodos individuales.
  - Tooltip al pasar el ratón con detalles del nodo (kind, filepath, docstring, herencia, aristas entrantes/salientes — excluyendo `CONTAINS` para no saturar).
  - Resaltado de vecinos al hover (resto de nodos atenuados).
  - Checkboxes para mostrar/ocultar cada tipo de arista.
  - Búsqueda por nombre que aumenta el tamaño de los nodos coincidentes.

### Decisiones de diseño

- **HTML autocontenido**: todo el grafo va en el HTML como JSON inline. Se puede abrir en cualquier navegador sin servidor, copiar a otro equipo, etc.
- **D3.js desde CDN**: para no embeber ~80 KB de librería. Si se necesita uso offline, basta con sustituir el `<script src="…d3.min.js">` por D3 inline.
- **No depende del análisis LLM**: el grafo refleja la estructura **sintáctica** del código. Útil para inspeccionar arquitectura aunque Ollama no esté disponible.
- **Etiquetas selectivas**: por defecto solo se muestra el label de módulos y clases (las funciones/métodos saturarían visualmente). Al hacer hover o búsqueda se revelan los demás.

### Helpers internos

| Función | Responsabilidad |
|---------|-----------------|
| `_graph_to_json(graph)` | Serializa nodos (con `id`, `kind`, `label`, `external`, `filepath`, `loc`, `docstring`, `bases`) y aristas (`source`, `target`, `relation`) |
| `_generate_html(graph_data, repo_name)` | Plantilla f-string con CSS + JS embebidos. Usa `{{` y `}}` literales para escapar las llaves de las funciones JS dentro de la f-string |
| `generate_visualization(...)` | Orquesta el flujo completo: parse → knowledge → JSON → HTML → file |
| `main()` | Wrapper de CLI con `argparse` |
