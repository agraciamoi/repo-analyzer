"""
tools/visualize.py — Genera una visualización HTML interactiva del grafo de conocimiento.

USO:
    python -m tools.visualize                           # usa tests/fake_repo
    python -m tools.visualize --local path/to/dir       # directorio local
    python -m tools.visualize --output mi_grafo.html    # nombre custom

Genera un archivo HTML autocontenido que se abre en cualquier navegador.
Usa D3.js (cargado desde CDN) para un layout force-directed interactivo.

FUNCIONALIDADES:
  - Nodos coloreados por tipo (módulo, clase, función, método)
  - Aristas coloreadas por relación (CONTAINS, INHERITS_FROM, CALLS)
  - Filtros para mostrar/ocultar tipos de arista
  - Zoom y arrastre de nodos
  - Tooltip con detalles al pasar el ratón
  - Búsqueda por nombre de nodo
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import webbrowser
from pathlib import Path
from typing import Any

from nodes.knowledge import build_knowledge_graph
from nodes.parse import parse_repo
from state import ModuleInfo

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path(
    os.environ.get(
        "REPORTS_DIR",
        str(Path.home() / ".repo-analyzer" / "reports"),
    )
)


def _graph_to_json(graph: Any) -> dict:
    """Convierte el nx.MultiDiGraph a un dict serializable."""
    nodes = []
    for n, d in graph.nodes(data=True):
        nodes.append(
            {
                "id": n,
                "kind": d.get("kind", ""),
                "label": d.get(
                    "label", n.split("::")[-1] if "::" in n else n.split(":")[-1]
                ),
                "external": d.get("external", False),
                "filepath": d.get("filepath", ""),
                "loc": d.get("loc", 0),
                "docstring": (d.get("docstring", "") or "")[:150],
                "bases": d.get("bases", []),
            }
        )

    edges = []
    for u, v, d in graph.edges(data=True):
        edges.append(
            {
                "source": u,
                "target": v,
                "relation": d.get("relation", ""),
            }
        )

    return {"nodes": nodes, "edges": edges}


def _generate_html(graph_data: dict, repo_name: str) -> str:
    """Genera el HTML completo con D3.js embebido."""
    data_json = json.dumps(graph_data, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Grafo de Conocimiento — {repo_name}</title>
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #1a1a2e; color: #e0e0e0; overflow: hidden; }}
#container {{ width: 100vw; height: 100vh; position: relative; }}
svg {{ width: 100%; height: 100%; }}
.controls {{ position: absolute; top: 16px; left: 16px; background: rgba(30,30,50,0.92); padding: 16px; border-radius: 10px; border: 1px solid rgba(255,255,255,0.1); max-width: 260px; }}
.controls h2 {{ font-size: 14px; font-weight: 600; margin-bottom: 10px; color: #fff; }}
.controls label {{ display: flex; align-items: center; gap: 6px; font-size: 12px; margin: 4px 0; cursor: pointer; }}
.controls input[type=checkbox] {{ accent-color: #7F77DD; }}
.controls input[type=text] {{ width: 100%; padding: 6px 8px; border-radius: 6px; border: 1px solid rgba(255,255,255,0.15); background: rgba(255,255,255,0.06); color: #e0e0e0; font-size: 12px; margin-top: 8px; outline: none; }}
.controls input[type=text]:focus {{ border-color: #7F77DD; }}
.legend {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 10px; }}
.legend span {{ display: flex; align-items: center; gap: 4px; font-size: 11px; }}
.legend i {{ width: 10px; height: 10px; border-radius: 50%; display: inline-block; }}
.tooltip {{ position: absolute; padding: 10px 14px; background: rgba(20,20,40,0.95); border: 1px solid rgba(127,119,221,0.4); border-radius: 8px; font-size: 12px; line-height: 1.5; pointer-events: none; opacity: 0; transition: opacity 0.15s; max-width: 320px; z-index: 100; }}
.tooltip b {{ color: #AFA9EC; }}
.tooltip .kind {{ color: #888; font-size: 11px; }}
.tooltip .doc {{ color: #9FE1CB; font-style: italic; margin-top: 4px; }}
.tooltip .rel {{ color: #F0997B; margin-top: 2px; }}
.stats {{ position: absolute; bottom: 16px; left: 16px; font-size: 11px; color: #666; }}
</style>
</head>
<body>
<div id="container">
<svg id="graph"></svg>
<div class="tooltip" id="tip"></div>
<div class="controls">
  <h2>Grafo de Conocimiento — {repo_name}</h2>
  <label><input type="checkbox" checked onchange="toggleEdge('CONTAINS')"> <i style="background:#555"></i> CONTAINS</label>
  <label><input type="checkbox" checked onchange="toggleEdge('INHERITS_FROM')"> <i style="background:#378ADD"></i> INHERITS_FROM</label>
  <label><input type="checkbox" checked onchange="toggleEdge('CALLS')"> <i style="background:#D85A30"></i> CALLS</label>
  <label><input type="checkbox" checked onchange="toggleEdge('IMPORTS')"> <i style="background:#639922"></i> IMPORTS</label>
  <input type="text" id="search" placeholder="Buscar nodo..." oninput="searchNode(this.value)">
  <div class="legend">
    <span><i style="background:#888"></i> módulo</span>
    <span><i style="background:#7F77DD"></i> clase</span>
    <span><i style="background:#1D9E75"></i> función</span>
    <span><i style="background:#5DCAA5"></i> método</span>
    <span><i style="background:#555;border:1px dashed #888"></i> externo</span>
  </div>
</div>
<div class="stats" id="stats"></div>
</div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/d3/7.9.0/d3.min.js"></script>
<script>
const DATA = {data_json};

const COLORS = {{
  module: '#888', class: '#7F77DD', function: '#1D9E75',
  method: '#5DCAA5', external: '#555'
}};
const SIZES = {{ module: 16, class: 12, function: 8, method: 5, external: 6 }};
const EDGE_COLORS = {{
  CONTAINS: '#444', INHERITS_FROM: '#378ADD',
  CALLS: '#D85A30', IMPORTS: '#3B6D11'
}};
const visible = {{ CONTAINS: true, INHERITS_FROM: true, CALLS: true, IMPORTS: true }};

const W = window.innerWidth, H = window.innerHeight;
const svg = d3.select('#graph').attr('viewBox', `0 0 ${{W}} ${{H}}`);
const g = svg.append('g');

svg.call(d3.zoom().scaleExtent([0.1, 6]).on('zoom', e => g.attr('transform', e.transform)));

const sim = d3.forceSimulation(DATA.nodes)
  .force('link', d3.forceLink(DATA.edges).id(d => d.id)
    .distance(d => d.relation === 'CONTAINS' ? 35 : d.relation === 'IMPORTS' ? 120 : 80)
    .strength(d => d.relation === 'CONTAINS' ? 0.9 : 0.15))
  .force('charge', d3.forceManyBody().strength(d => d.external ? -30 : -80))
  .force('center', d3.forceCenter(W / 2, H / 2))
  .force('collision', d3.forceCollide().radius(d => SIZES[d.kind] + 4));

const edgeG = g.append('g');
const nodeG = g.append('g');
const labelG = g.append('g');

let links = edgeG.selectAll('line').data(DATA.edges).join('line')
  .attr('stroke', d => EDGE_COLORS[d.relation])
  .attr('stroke-width', d => d.relation === 'CALLS' ? 2.5 : d.relation === 'INHERITS_FROM' ? 1.8 : 0.4)
  .attr('stroke-dasharray', d => d.relation === 'INHERITS_FROM' ? '6 3' : null)
  .attr('stroke-opacity', d => d.relation === 'CONTAINS' ? 0.3 : 0.7);

const nodes = nodeG.selectAll('circle').data(DATA.nodes).join('circle')
  .attr('r', d => SIZES[d.kind])
  .attr('fill', d => COLORS[d.kind])
  .attr('stroke', d => d.external ? '#888' : 'rgba(255,255,255,0.3)')
  .attr('stroke-width', d => d.external ? 1 : 0.5)
  .attr('stroke-dasharray', d => d.external ? '2 2' : null)
  .style('cursor', 'pointer')
  .call(d3.drag()
    .on('start', (e, d) => {{ if (!e.active) sim.alphaTarget(0.3).restart(); d.fx = d.x; d.fy = d.y; }})
    .on('drag', (e, d) => {{ d.fx = e.x; d.fy = e.y; }})
    .on('end', (e, d) => {{ if (!e.active) sim.alphaTarget(0); d.fx = null; d.fy = null; }}));

const labels = labelG.selectAll('text').data(DATA.nodes).join('text')
  .text(d => d.label)
  .attr('font-size', d => d.kind === 'module' ? 11 : d.kind === 'class' ? 10 : 0)
  .attr('fill', 'rgba(255,255,255,0.7)')
  .attr('font-family', '-apple-system, sans-serif')
  .attr('text-anchor', 'middle')
  .attr('dy', d => SIZES[d.kind] + 14)
  .style('pointer-events', 'none');

const tip = document.getElementById('tip');

nodes.on('mouseover', (e, d) => {{
  const parts = [`<b>${{d.label}}</b> <span class="kind">(${{d.kind}})</span>`];
  if (d.filepath) parts.push(`📁 ${{d.filepath}}`);
  if (d.docstring) parts.push(`<div class="doc">${{d.docstring}}</div>`);
  if (d.bases && d.bases.length) parts.push(`Hereda de: ${{d.bases.join(', ')}}`);

  const incoming = DATA.edges.filter(l =>
    (typeof l.target === 'object' ? l.target.id : l.target) === d.id && l.relation !== 'CONTAINS');
  const outgoing = DATA.edges.filter(l =>
    (typeof l.source === 'object' ? l.source.id : l.source) === d.id && l.relation !== 'CONTAINS');

  incoming.forEach(l => {{
    const s = typeof l.source === 'object' ? l.source : DATA.nodes.find(n => n.id === l.source);
    parts.push(`<div class="rel">← ${{l.relation}}: ${{s.label}}</div>`);
  }});
  outgoing.forEach(l => {{
    const t = typeof l.target === 'object' ? l.target : DATA.nodes.find(n => n.id === l.target);
    parts.push(`<div class="rel">→ ${{l.relation}}: ${{t.label}}</div>`);
  }});

  tip.innerHTML = parts.join('');
  tip.style.opacity = 1;
  tip.style.left = Math.min(e.clientX + 14, W - 340) + 'px';
  tip.style.top = (e.clientY - 10) + 'px';

  nodes.attr('opacity', n => n === d || DATA.edges.some(l => {{
    const si = typeof l.source === 'object' ? l.source.id : l.source;
    const ti = typeof l.target === 'object' ? l.target.id : l.target;
    return (si === d.id && ti === n.id) || (ti === d.id && si === n.id);
  }}) ? 1 : 0.08);
  labels.attr('opacity', n => n === d ? 1 : 0.05);
  links.attr('opacity', l => {{
    const si = typeof l.source === 'object' ? l.source.id : l.source;
    const ti = typeof l.target === 'object' ? l.target.id : l.target;
    return si === d.id || ti === d.id ? 1 : 0.03;
  }});
}}).on('mouseout', () => {{
  tip.style.opacity = 0;
  nodes.attr('opacity', 1);
  labels.attr('opacity', d => d.kind === 'module' || d.kind === 'class' ? 1 : 0);
  links.attr('opacity', l => visible[l.relation] ? (l.relation === 'CONTAINS' ? 0.3 : 0.7) : 0);
}});

labels.attr('opacity', d => d.kind === 'module' || d.kind === 'class' ? 1 : 0);

sim.on('tick', () => {{
  links.attr('x1', d => d.source.x).attr('y1', d => d.source.y)
       .attr('x2', d => d.target.x).attr('y2', d => d.target.y);
  nodes.attr('cx', d => d.x).attr('cy', d => d.y);
  labels.attr('x', d => d.x).attr('y', d => d.y);
}});

document.getElementById('stats').textContent =
  `${{DATA.nodes.length}} nodos · ${{DATA.edges.length}} aristas`;

function toggleEdge(rel) {{
  visible[rel] = !visible[rel];
  links.attr('display', d => visible[d.relation] ? null : 'none');
}}

function searchNode(query) {{
  if (!query) {{
    nodes.attr('opacity', 1).attr('r', d => SIZES[d.kind]);
    labels.attr('opacity', d => d.kind === 'module' || d.kind === 'class' ? 1 : 0);
    return;
  }}
  const q = query.toLowerCase();
  nodes.attr('opacity', d => d.label.toLowerCase().includes(q) ? 1 : 0.08)
       .attr('r', d => d.label.toLowerCase().includes(q) ? SIZES[d.kind] * 1.8 : SIZES[d.kind]);
  labels.attr('opacity', d => d.label.toLowerCase().includes(q) ? 1 : 0.05)
        .attr('font-size', d => d.label.toLowerCase().includes(q) ? 12 : (d.kind === 'module' ? 11 : 0));
}}
</script>
</body>
</html>"""


def generate_visualization(
    repo_path: str,
    output_path: str | None = None,
    open_browser: bool = True,
) -> str:
    """
    Genera la visualización HTML del grafo y retorna el path.

    Args:
        repo_path: Path al repositorio a analizar
        output_path: Path del HTML de salida (auto-generado si None)
        open_browser: Si True, abre el HTML en el navegador por defecto

    Returns:
        Path del archivo HTML generado
    """
    repo_root = Path(repo_path).resolve()
    repo_name = repo_root.name

    # Ejecutar parse + knowledge
    parse_result = parse_repo({"repo_path": str(repo_root)})
    modules = parse_result.get("modules_analysis", [])

    if not modules:
        print("No se encontraron módulos para visualizar.")
        return ""

    kg_result = build_knowledge_graph({"modules_analysis": modules})
    graph = kg_result["knowledge_graph"]

    # Convertir a JSON
    graph_data = _graph_to_json(graph)

    # Generar HTML
    html = _generate_html(graph_data, repo_name)

    # Guardar
    if output_path:
        out = Path(output_path)
    else:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out = OUTPUT_DIR / f"{repo_name}_graph.html"

    out.write_text(html, encoding="utf-8")
    print(f"Visualización generada: {out}")

    if open_browser:
        webbrowser.open(str(out.resolve()))

    return str(out)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Genera visualización interactiva del grafo de conocimiento",
    )
    parser.add_argument("target", nargs="?", default=None)
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--output", "-o", default=None, help="Path del HTML de salida")
    parser.add_argument(
        "--no-open", action="store_true", help="No abrir el navegador automáticamente"
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s │ %(name)s │ %(message)s",
    )

    local_path = args.target
    if local_path is None:
        local_path = str(Path(__file__).parent.parent.parent / "tests" / "fake_repo")

    generate_visualization(
        repo_path=local_path,
        output_path=args.output,
        open_browser=not args.no_open,
    )


if __name__ == "__main__":
    main()
