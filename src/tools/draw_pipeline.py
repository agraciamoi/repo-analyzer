"""
tools/draw_pipeline.py — Genera una imagen del pipeline LangGraph.

USO:
    python -m tools.draw_pipeline                       # genera pipeline.png
    python -m tools.draw_pipeline -o imgs/pipeline.png  # ruta custom
    python -m tools.draw_pipeline --mermaid             # imprime código Mermaid
    python -m tools.draw_pipeline --html                # genera HTML interactivo

MÉTODOS DE RENDERIZADO (en orden de preferencia):
  1. PNG via mermaid.ink API (requiere internet)
  2. HTML autocontenido con Mermaid.js (siempre funciona)
  3. Código Mermaid para pegar en https://mermaid.live
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _generate_html(mermaid_code: str, title: str = "Pipeline") -> str:
    """Genera un HTML autocontenido que renderiza el diagrama Mermaid."""
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<title>{title}</title>
<style>
  body {{ display: flex; justify-content: center; align-items: center;
         min-height: 100vh; margin: 0; background: #1a1a2e; }}
  .mermaid {{ background: white; padding: 40px; border-radius: 12px;
             max-width: 90vw; }}
</style>
</head>
<body>
<pre class="mermaid">
{mermaid_code}
</pre>
<script src="https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js"></script>
<script>mermaid.initialize({{ startOnLoad: true, theme: 'default' }});</script>
</body>
</html>"""


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Genera imagen del pipeline LangGraph",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Ruta del archivo de salida",
    )
    parser.add_argument(
        "--mermaid",
        action="store_true",
        help="Imprimir código Mermaid en consola",
    )
    parser.add_argument(
        "--html",
        action="store_true",
        help="Generar HTML interactivo en vez de PNG",
    )
    args = parser.parse_args()

    from graph import build_graph

    app = build_graph()
    mermaid_code = app.get_graph().draw_mermaid()

    # ── Modo Mermaid: solo imprimir código ──
    if args.mermaid:
        print(mermaid_code)
        print()
        print("Pega este código en https://mermaid.live para visualizarlo")
        return

    # ── Modo HTML: siempre funciona ──
    if args.html:
        output = Path(args.output or "pipeline.html")
        html = _generate_html(mermaid_code, "Pipeline repo-analyzer")
        output.write_text(html, encoding="utf-8")
        print(f"✅ HTML generado: {output.resolve()}")

        import webbrowser

        webbrowser.open(str(output.resolve()))
        return

    # ── Modo PNG (default): intenta la API, fallback a HTML ──
    output = Path(args.output or "pipeline.png")

    try:
        png_data = app.get_graph().draw_mermaid_png()
        output.write_bytes(png_data)
        print(f"✅ PNG generado: {output.resolve()}")
    except Exception as exc:
        print(f"No se pudo generar PNG: {exc}")
        print()

        # Fallback a HTML
        html_output = output.with_suffix(".html")
        html = _generate_html(mermaid_code, "Pipeline repo-analyzer")
        html_output.write_text(html, encoding="utf-8")
        print(f"✅ Alternativa HTML generada: {html_output.resolve()}")

        import webbrowser

        webbrowser.open(str(html_output.resolve()))


if __name__ == "__main__":
    main()
