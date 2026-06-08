# `src/utils/` — Utilidades transversales

> **Estado actual**: directorio reservado, sin contenido funcional. Solo contiene un `__init__.py` vacío para que Python lo trate como paquete.

Este paquete está pensado como punto único de aterrizaje para **utilidades genéricas que se compartan entre varios módulos** del proyecto: helpers de logging, formato, manejo de paths, conversiones, etc.

```
utils/
└── __init__.py    # vacío
```

---

## ¿Por qué existe si está vacío?

Mantener el paquete creado desde el principio evita refactors disruptivos cuando aparezcan utilidades que no encajen en `nodes/` ni en `tools/`. Reservar el espacio es barato; reorganizar imports en todo el repo más adelante, no.

## Cuándo añadir algo aquí

Una utilidad merece ir a `utils/` si cumple **al menos dos** de estos criterios:

- **Reutilizada** por más de un nodo o herramienta.
- **Sin estado** propio del pipeline (no depende de `PipelineState`).
- **Genérica**: no es lógica de negocio del análisis, sino plumbing (paths, strings, hashes, logging…).

Si la utilidad solo la usa un nodo, **suele ser mejor mantenerla en ese nodo** como función privada (`_helper`) hasta que aparezca un segundo consumidor — la duplicación temprana es preferible a la abstracción prematura.

## Candidatos naturales (a futuro)

- Configuración centralizada (lectura de variables de entorno con defaults coherentes — hoy duplicada entre `analyze.py`, `index.py` y `report.py`).
- Cliente HTTP a Ollama compartido entre `analyze.py` (chat) e `index.py` (embeddings).
- Helpers de paths multiplataforma.
- Formateadores comunes para el resumen en consola y el informe Markdown.
