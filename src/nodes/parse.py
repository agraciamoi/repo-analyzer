"""
nodes/parse.py — Nodo que parsea el repositorio clonado usando el módulo `ast`.

ESTE ES EL NODO MÁS IMPORTANTE DEL PIPELINE DETERMINISTA.
──────────────────────────────────────────────────────────
Toma el repo clonado, recorre todos los .py, y para cada uno extrae
su estructura completa: imports, clases (con herencia y métodos),
funciones top-level, docstrings, líneas de código, y LLAMADAS entre
funciones con resolución intra-módulo (Nivel B).

ARQUITECTURA DE DOS PASADAS
───────────────────────────
El parseo de cada archivo se realiza en dos pasadas sobre el AST:

  PASADA 1: _build_symbol_table()
    Recolecta nombres de funciones top-level y métodos por clase,
    incluyendo las bases de cada clase para resolución de herencia.
    Esto es necesario porque una función A puede llamar a una función B
    definida MÁS ABAJO en el archivo.

  PASADA 2: _ModuleVisitor con la tabla disponible
    Extrae toda la información, incluyendo las llamadas dentro de cada
    función. Para cada llamada, intenta resolverla contra la tabla de
    símbolos, incluyendo métodos heredados de clases del mismo módulo.
"""

from __future__ import annotations

import ast
import logging
from pathlib import Path
from typing import Any, TypedDict

from state import (
    ArgumentInfo,
    CallInfo,
    ClassInfo,
    FunctionInfo,
    ImportInfo,
    ModuleInfo,
    PipelineState,
)

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────
# Directorios que NUNCA queremos parsear.
# ─────────────────────────────────────────────────────────────

SKIP_DIRS_EXACT: set[str] = {
    "__pycache__",
    ".git",
    ".hg",
    ".svn",
    "venv",
    ".venv",
    "env",
    ".env",
    "node_modules",
    ".tox",
    ".nox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    "site-packages",
}

SKIP_DIRS_SUFFIXES: tuple[str, ...] = (".egg-info",)


# ─────────────────────────────────────────────────────────────
# Utilidades AST → strings
# ─────────────────────────────────────────────────────────────


def _unparse_node(node: ast.expr | None) -> str:
    """Convierte un nodo AST a su representación como código Python."""
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:
        return repr(node)


def _extract_decorator_names(decorator_list: list[ast.expr]) -> list[str]:
    """Extrae los nombres de los decoradores como strings."""
    return [_unparse_node(deco) for deco in decorator_list]


def _extract_arguments(args_node: ast.arguments) -> list[ArgumentInfo]:
    """
    Extrae la información de todos los argumentos de una función.

    TRUCO con defaults: la lista de defaults se alinea por la DERECHA
    con los argumentos. `def foo(a, b, c=1, d=2)`:
      args = [a, b, c, d], defaults = [1, 2]
    Offset = 4 - 2 = 2, así defaults[0] va con args[2].
    """
    result: list[ArgumentInfo] = []

    all_positional = args_node.posonlyargs + args_node.args
    defaults = args_node.defaults
    default_offset = len(all_positional) - len(defaults)

    for i, arg in enumerate(all_positional):
        if arg.arg in ("self", "cls"):
            continue
        default_idx = i - default_offset
        default_value = (
            _unparse_node(defaults[default_idx])
            if 0 <= default_idx < len(defaults)
            else ""
        )
        result.append(
            ArgumentInfo(
                name=arg.arg,
                annotation=_unparse_node(arg.annotation),
                default=default_value,
            )
        )

    if args_node.vararg:
        result.append(
            ArgumentInfo(
                name=f"*{args_node.vararg.arg}",
                annotation=_unparse_node(args_node.vararg.annotation),
            )
        )

    for i, arg in enumerate(args_node.kwonlyargs):
        kw_default = ""
        if i < len(args_node.kw_defaults) and args_node.kw_defaults[i] is not None:
            kw_default = _unparse_node(args_node.kw_defaults[i])
        result.append(
            ArgumentInfo(
                name=arg.arg,
                annotation=_unparse_node(arg.annotation),
                default=kw_default,
            )
        )

    if args_node.kwarg:
        result.append(
            ArgumentInfo(
                name=f"**{args_node.kwarg.arg}",
                annotation=_unparse_node(args_node.kwarg.annotation),
            )
        )

    return result


# ─────────────────────────────────────────────────────────────
# Tabla de símbolos y resolución de llamadas (Nivel B)
#
# La extracción de CALLS funciona en DOS PASADAS sobre el AST:
#
#   PASADA 1: _build_symbol_table()
#     Construye un índice de funciones top-level, clases con sus
#     métodos, y bases de cada clase (para herencia intra-módulo).
#
#   PASADA 2: _ModuleVisitor con la tabla disponible
#     Extrae toda la información, incluyendo llamadas resueltas.
# ─────────────────────────────────────────────────────────────


class _SymbolTable(TypedDict):
    """
    Índice de símbolos top-level de un módulo.

    `classes` mapea nombre → {"methods": set[str], "bases": list[str]}
    Las bases se guardan como strings (nombres simples) para poder
    resolver herencia intra-módulo.
    """

    functions: set[str]
    classes: dict[str, dict[str, Any]]  # name → {"methods": set, "bases": list}


def _build_symbol_table(tree: ast.Module) -> _SymbolTable:
    """
    PASADA 1: Recolecta nombres declarados a nivel top del módulo.

    Para cada clase registra:
      - methods: conjunto de nombres de métodos directos
      - bases: lista de nombres de clases base (strings simples)

    Las bases se necesitan para resolver herencia: si Admin hereda de
    User y ambos están en el mismo módulo, `self._validate()` dentro
    de Admin se puede resolver a `User._validate` si Admin no lo
    sobreescribe.
    """
    functions: set[str] = set()
    classes: dict[str, dict[str, Any]] = {}

    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.add(node.name)
        elif isinstance(node, ast.ClassDef):
            method_names: set[str] = set()
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    method_names.add(child.name)
            # Extraer bases como nombres simples (solo ast.Name, no Attribute)
            base_names: list[str] = []
            for base in node.bases:
                if isinstance(base, ast.Name):
                    base_names.append(base.id)
                # ast.Attribute (e.g. abc.ABC) → no se puede resolver intra-módulo
                # ast.Subscript (e.g. Generic[T]) → se ignora para herencia
            classes[node.name] = {
                "methods": method_names,
                "bases": base_names,
            }

    return {"functions": functions, "classes": classes}


def _get_all_methods(
    class_name: str,
    symbol_table: _SymbolTable,
    _visited: set[str] | None = None,
) -> set[str]:
    """
    Retorna TODOS los métodos accesibles en una clase, incluyendo heredados.

    Recorre la cadena de herencia dentro del módulo (solo bases que estén
    en symbol_table["classes"]). Bases externas se ignoran silenciosamente.

    Usa un set `_visited` para prevenir ciclos (herencia circular, que
    es inválida en Python pero puede aparecer en archivos con errores).

    Ejemplo:
      class User:      methods = {__init__, _validate, greet}
      class Admin(User): methods = {grant_permission}
      _get_all_methods("Admin") → {grant_permission, __init__, _validate, greet}
    """
    if _visited is None:
        _visited = set()
    if class_name in _visited:
        return set()  # Ciclo detectado
    _visited.add(class_name)

    class_info = symbol_table["classes"].get(class_name)
    if class_info is None:
        return set()

    # Empezar con los métodos directos
    all_methods = set(class_info["methods"])

    # Añadir métodos heredados de cada base que esté en el mismo módulo
    for base_name in class_info["bases"]:
        if base_name in symbol_table["classes"]:
            inherited = _get_all_methods(base_name, symbol_table, _visited)
            # Los métodos directos tienen prioridad (override)
            all_methods |= inherited

    return all_methods


def _find_defining_class(
    method_name: str,
    class_name: str,
    symbol_table: _SymbolTable,
    _visited: set[str] | None = None,
) -> str:
    """
    Encuentra la clase que DEFINE un método (puede ser heredado).

    Si Admin hereda de User y llama self._validate(), queremos que
    la arista CALLS apunte a "User._validate" no a "Admin._validate"
    (que no existe como definición).

    Retorna "ClassName" de la clase que define el método, o "" si
    no se encuentra en la cadena de herencia intra-módulo.
    """
    if _visited is None:
        _visited = set()
    if class_name in _visited:
        return ""
    _visited.add(class_name)

    class_info = symbol_table["classes"].get(class_name)
    if class_info is None:
        return ""

    # ¿Lo define directamente esta clase?
    if method_name in class_info["methods"]:
        return class_name

    # Buscar en las bases (intra-módulo)
    for base_name in class_info["bases"]:
        if base_name in symbol_table["classes"]:
            found = _find_defining_class(method_name, base_name, symbol_table, _visited)
            if found:
                return found

    return ""


def _resolve_call(
    callee_node: ast.expr,
    symbol_table: _SymbolTable,
    current_class: str | None,
) -> str:
    """
    Intenta resolver una llamada contra la tabla de símbolos del módulo.

    CASOS RESUELTOS (Nivel B):
    ──────────────────────────
    1. Nombre simple: foo() → "foo", User() → "User"
    2. self.X() / cls.X() → "DefiningClass.X" (con herencia)
    3. ClassName.method() → "ClassName.method" (referencia directa)

    CASOS NO RESUELTOS (devuelven ""):
    ──────────────────────────────────
    - obj.method() (no sabemos el tipo de obj)
    - module.func() (cross-module — Nivel C)
    - super().method(), foo()() (formas sintácticas complejas)
    """
    # Caso 1: Nombre simple — `foo()` o `MyClass()`
    if isinstance(callee_node, ast.Name):
        name = callee_node.id
        if name in symbol_table["functions"]:
            return name
        if name in symbol_table["classes"]:
            return name
        return ""

    # Caso 2 y 3: Acceso a atributo — `X.Y()`
    if isinstance(callee_node, ast.Attribute):
        method_name = callee_node.attr
        if not isinstance(callee_node.value, ast.Name):
            return ""

        left_name = callee_node.value.id

        # self.X() o cls.X() dentro de una clase — con herencia
        if left_name in ("self", "cls") and current_class is not None:
            all_methods = _get_all_methods(current_class, symbol_table)
            if method_name in all_methods:
                definer = _find_defining_class(method_name, current_class, symbol_table)
                return f"{definer}.{method_name}" if definer else ""
            return ""

        # ClassName.method() — referencia explícita
        if left_name in symbol_table["classes"]:
            all_methods = _get_all_methods(left_name, symbol_table)
            if method_name in all_methods:
                definer = _find_defining_class(method_name, left_name, symbol_table)
                return f"{definer}.{method_name}" if definer else ""
            return ""

        return ""

    return ""


class _CallCollector(ast.NodeVisitor):
    """
    Sub-visitor que recolecta nodos ast.Call dentro del cuerpo de UNA función.

    NO desciende en definiciones anidadas (def/class dentro de la función),
    porque sus llamadas pertenecen a esas entidades, no a la función externa.
    """

    def __init__(self) -> None:
        self.calls: list[ast.Call] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        pass  # NO recursar

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        pass

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        pass

    def visit_Call(self, node: ast.Call) -> None:
        self.calls.append(node)
        self.generic_visit(node)  # Sí recursar para `outer(inner())`


def _extract_calls(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
    symbol_table: _SymbolTable,
    current_class: str | None,
) -> list[CallInfo]:
    """Extrae todas las llamadas del cuerpo de una función."""
    collector = _CallCollector()
    for stmt in func_node.body:
        collector.visit(stmt)

    result: list[CallInfo] = []
    for call_node in collector.calls:
        callee_str = _unparse_node(call_node.func)
        if not callee_str:
            continue
        resolved = _resolve_call(call_node.func, symbol_table, current_class)
        result.append(
            CallInfo(
                callee=callee_str,
                lineno=call_node.lineno,
                resolved=resolved,
            )
        )
    return result


# ─────────────────────────────────────────────────────────────
# El Visitor: el corazón del parser
# ─────────────────────────────────────────────────────────────


class _ModuleVisitor(ast.NodeVisitor):
    """
    Recorre el AST de un módulo Python y extrae su estructura.

    Recibe una `symbol_table` pre-construida en la pasada 1 para
    resolver llamadas intra-módulo (incluyendo herencia).
    """

    def __init__(self, symbol_table: _SymbolTable) -> None:
        self.symbol_table = symbol_table
        self.imports: list[ImportInfo] = []
        self.classes: list[ClassInfo] = []
        self.functions: list[FunctionInfo] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(
                ImportInfo(
                    module=alias.name,
                    names=[alias.name],
                    alias=alias.asname or "",
                )
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        dots = "." * (node.level or 0)
        module_name = f"{dots}{node.module}" if node.module else dots
        for alias in node.names:
            self.imports.append(
                ImportInfo(
                    module=module_name,
                    names=[alias.name],
                    alias=alias.asname or "",
                )
            )

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.functions.append(
            self._extract_function(node, is_async=False, current_class=None)
        )

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.functions.append(
            self._extract_function(node, is_async=True, current_class=None)
        )

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        bases = [_unparse_node(b) for b in node.bases if _unparse_node(b)]
        methods: list[FunctionInfo] = []
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef):
                methods.append(
                    self._extract_function(
                        child, is_async=False, current_class=node.name
                    )
                )
            elif isinstance(child, ast.AsyncFunctionDef):
                methods.append(
                    self._extract_function(
                        child, is_async=True, current_class=node.name
                    )
                )
        self.classes.append(
            ClassInfo(
                name=node.name,
                lineno=node.lineno,
                bases=bases,
                decorators=_extract_decorator_names(node.decorator_list),
                docstring=ast.get_docstring(node) or "",
                methods=methods,
            )
        )
        # ⚠️ Sin generic_visit

    def _extract_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        is_async: bool,
        current_class: str | None,
    ) -> FunctionInfo:
        return FunctionInfo(
            name=node.name,
            lineno=node.lineno,
            is_async=is_async,
            args=_extract_arguments(node.args),
            return_annotation=_unparse_node(node.returns),
            decorators=_extract_decorator_names(node.decorator_list),
            docstring=ast.get_docstring(node) or "",
            calls=_extract_calls(node, self.symbol_table, current_class),
        )


# ─────────────────────────────────────────────────────────────
# Parseo de un archivo individual
# ─────────────────────────────────────────────────────────────


def _parse_single_file(
    filepath: Path,
    repo_root: Path,
) -> tuple[ModuleInfo | None, str | None]:
    """Parsea un único archivo .py y devuelve su ModuleInfo."""
    relative_path = str(filepath.relative_to(repo_root))

    try:
        source = filepath.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, f"[parse] No se pudo leer '{relative_path}': {exc}"

    try:
        tree = ast.parse(source, filename=relative_path)
    except SyntaxError as exc:
        return None, (
            f"[parse] SyntaxError en '{relative_path}' "
            f"línea {exc.lineno}: {exc.msg}"
        )
    except Exception as exc:
        return None, f"[parse] Error parseando '{relative_path}': {exc}"

    # ── PASADA 1: Tabla de símbolos ──
    symbol_table = _build_symbol_table(tree)

    # ── PASADA 2: Visitor completo ──
    visitor = _ModuleVisitor(symbol_table)
    visitor.visit(tree)

    loc = sum(
        1
        for line in source.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )

    try:
        module_info = ModuleInfo(
            filepath=relative_path,
            docstring=ast.get_docstring(tree) or "",
            imports=visitor.imports,
            classes=visitor.classes,
            functions=visitor.functions,
            loc=loc,
        )
    except Exception as exc:
        return None, (
            f"[parse] Error construyendo ModuleInfo para '{relative_path}': {exc}"
        )

    return module_info, None


# ─────────────────────────────────────────────────────────────
# Filtrado de directorios
# ─────────────────────────────────────────────────────────────


def _should_skip_dir(dir_path: Path) -> bool:
    for part in dir_path.parts:
        if part in SKIP_DIRS_EXACT:
            return True
        if part.endswith(SKIP_DIRS_SUFFIXES):
            return True
    return False


# ─────────────────────────────────────────────────────────────
# Nodo principal
# ─────────────────────────────────────────────────────────────


def parse_repo(state: PipelineState) -> dict[str, Any]:
    """Nodo LangGraph: parsea todos los .py del repositorio clonado."""
    repo_path_str: str = state.get("repo_path", "")

    if not repo_path_str:
        return {
            "modules_analysis": [],
            "errors": ["[parse] repo_path está vacío — ¿falló el clone?"],
        }

    repo_root = Path(repo_path_str)
    if not repo_root.is_dir():
        return {
            "modules_analysis": [],
            "errors": [f"[parse] '{repo_path_str}' no es un directorio válido."],
        }

    py_files: list[Path] = []
    for py_file in sorted(repo_root.rglob("*.py")):
        relative = py_file.relative_to(repo_root)
        if _should_skip_dir(relative):
            continue
        py_files.append(py_file)

    if not py_files:
        return {
            "modules_analysis": [],
            "errors": [f"[parse] No se encontraron archivos .py en '{repo_root}'."],
        }

    logger.info(f"Encontrados {len(py_files)} archivos .py para parsear.")

    modules: list[ModuleInfo] = []
    errors: list[str] = []

    for py_file in py_files:
        module_info, error = _parse_single_file(py_file, repo_root)
        if error:
            errors.append(error)
            continue
        if module_info:
            modules.append(module_info)

    logger.info(f"Parseo completado: {len(modules)} módulos OK, {len(errors)} errores.")

    return {
        "modules_analysis": modules,
        "errors": errors,
    }
