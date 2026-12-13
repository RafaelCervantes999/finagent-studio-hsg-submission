"""The Blueprint's deterministic P4 code checks (no model call, nothing is imported or executed):

conformance_check  every design class is defined in its planned module with every design method (blocking: the
                   code must visibly follow the approved design)
sequence_check     every message between two design classes in a sequence diagram appears as a call in the
                   caller's module (reported: confirms that the call exists, not its order or condition)
fin_lint           financial hygiene outside the user interface: float on amounts, hidden current-time calls in
                   calculations, round() on amounts (reported, and sent back to the Developer once in the run)
safety_scan        process, shell, network-server and dynamic-code calls or imports a generated financial app never
                   needs (blocking; the OS sandbox and the scrubbed environment stay the main protection)

Used by the module result schema (the Developer corrects safety findings and fin_lint notes in the same run) and by
check_assembly (the final P4 submission). Known limits, as documented in the Blueprint: checks are structural; a
call through a differently named helper or a dynamic dispatch is not recognised; logic inside methods is checked by
the tests, not here.
"""
from __future__ import annotations

import ast
import re

from finagent.artifacts.design import DesignModel
from finagent.orchestrator.design_checks import MESSAGE, PARTICIPANT

# ---------- safety_scan ----------

FORBIDDEN_IMPORTS = {"subprocess", "socket", "socketserver", "ctypes", "pickle", "marshal", "shelve", "multiprocessing",
                     "pty", "telnetlib", "ftplib", "smtplib", "http.server", "xmlrpc", "code", "codeop"}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint"}
FORBIDDEN_ATTRIBUTES = {("os", "system"), ("os", "popen"), ("os", "fork"), ("os", "kill"), ("os", "killpg"),
                        ("shutil", "rmtree"), ("os", "execv"), ("os", "execve"), ("os", "execl"), ("os", "execvp"),
                        ("os", "spawnl"), ("os", "spawnv"), ("os", "posix_spawn")}


def safety_findings(source: str) -> list[str]:
    """Dangerous imports and calls, each with its line. Empty for code that does not parse (reported elsewhere)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in FORBIDDEN_IMPORTS or alias.name.split(".")[0] in FORBIDDEN_IMPORTS:
                    found.append(f"line {node.lineno}: imports {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module in FORBIDDEN_IMPORTS or node.module.split(".")[0] in FORBIDDEN_IMPORTS:
                found.append(f"line {node.lineno}: imports from {node.module}")
            elif node.module in {"os", "shutil"}:
                for alias in node.names:
                    if (node.module, alias.name) in FORBIDDEN_ATTRIBUTES:
                        found.append(f"line {node.lineno}: imports {node.module}.{alias.name}")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_CALLS:
                found.append(f"line {node.lineno}: calls {func.id}()")
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) \
                    and (func.value.id, func.attr) in FORBIDDEN_ATTRIBUTES:
                found.append(f"line {node.lineno}: calls {func.value.id}.{func.attr}()")
    return found


# ---------- fin_lint ----------

MONEY_WORDS = re.compile(r"amount|total|balance|price|cost|fee|payment|paid|outstanding|receivable|payable|budget|"
                         r"spend|spent|value|money|sum|subtotal|tax|vat|net|gross|cash|limit", re.IGNORECASE)
NOW_CALLS = {("datetime", "now"), ("datetime", "today"), ("datetime", "utcnow"), ("date", "today"), ("time", "time")}


def _name_of(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _name_of(node.value)
    return ""


def _mentions_money(node: ast.AST) -> bool:
    """A name or attribute inside the expression reads like an amount (amount, total, fee, balance, ...)."""
    return any(isinstance(n, (ast.Name, ast.Attribute)) and MONEY_WORDS.search(_name_of(n)) for n in ast.walk(node))


def _float_annotation(annotation: ast.AST | None) -> bool:
    return annotation is not None and any(isinstance(n, ast.Name) and n.id == "float" for n in ast.walk(annotation))


def fin_lint(source: str, layer: str = "") -> list[str]:
    """Financial hygiene notes for modules outside the user interface (the UI may convert to float for charts)."""
    if layer == "ui":
        return []
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    floats, clocks, rounding = set(), set(), set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args.args + node.args.kwonlyargs
            for argument in arguments:
                if _float_annotation(argument.annotation) and MONEY_WORDS.search(argument.arg):
                    floats.add(node.lineno)
            if _float_annotation(node.returns) and MONEY_WORDS.search(node.name):
                floats.add(node.lineno)
            defaults = {id(d) for d in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]}
            for inner in ast.walk(node):
                if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) \
                        and (_name_of(inner.func.value), inner.func.attr) in NOW_CALLS and id(inner) not in defaults:
                    clocks.add(inner.lineno)
        elif isinstance(node, ast.AnnAssign) and _float_annotation(node.annotation) \
                and MONEY_WORDS.search(_name_of(node.target)):
            floats.add(node.lineno)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            argument = node.args[0] if node.args else None
            if node.func.id == "float" and argument is not None and _mentions_money(argument):
                floats.add(node.lineno)
            elif node.func.id == "round" and argument is not None and _mentions_money(argument):
                rounding.add(node.lineno)
    notes = []
    if floats:
        notes.append(f"amounts typed or converted as float (lines {', '.join(map(str, sorted(floats)))}): "
                     "money uses Decimal")
    if clocks:
        notes.append(f"hidden current-time calls in calculations (lines {', '.join(map(str, sorted(clocks)))}): "
                     "receive the date (as_of) as a parameter so results are reproducible")
    if rounding:
        notes.append(f"round() on amounts (lines {', '.join(map(str, sorted(rounding)))}): use "
                     "Decimal.quantize with an explicit rounding rule")
    return notes


# ---------- conformance_check ----------

def _outline(source: str) -> dict[str, set[str]] | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    return {node.name: {item.name for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for node in tree.body if isinstance(node, ast.ClassDef)}


def conformance_findings_for(class_name: str, methods: list[str], path: str, source: str) -> str | None:
    """One module against its design class: what is missing, or None."""
    outline = _outline(source)
    if outline is None:
        return None
    if class_name not in outline:
        return f"{path} does not define the design class {class_name}"
    missing = [m for m in methods if m not in outline[class_name]]
    return f"{path}: {class_name} lacks the design methods {', '.join(missing)}" if missing else None


def conformance_findings(model: DesignModel, modules: dict[str, tuple[str, str]]) -> list[str]:
    """modules: path -> (design class name, source). Missing classes and design methods, per module."""
    found = []
    for path, (class_name, source) in modules.items():
        try:
            methods = [m.name for m in model.get_class(class_name).methods]
        except KeyError:
            continue
        finding = conformance_findings_for(class_name, methods, path, source)
        if finding:
            found.append(finding)
    return found


# ---------- sequence_check ----------

def sequence_messages(text: str) -> list[tuple[str, str, str]]:
    """(caller class, callee class, method) for every synchronous message between two design classes. Participants
    are written either "Invoice" as CLS_Invoice or "CLS_Invoice" as Invoice; both are understood."""
    aliases = {}
    for label, word, alias in PARTICIPANT.findall(text):
        name = label or word
        if alias.startswith("CLS_"):
            aliases[alias] = alias[4:]
        elif name.startswith("CLS_"):
            aliases[alias] = name[4:]
    return [(aliases[a], aliases[b], method) for a, b, method in MESSAGE.findall(text)
            if a in aliases and b in aliases]


def _called_names(source: str, class_name: str) -> set[str] | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    scope = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name), tree)
    names = set()
    for node in ast.walk(scope):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)
            elif isinstance(node.func, ast.Name):
                names.add(node.func.id)
    return names


def sequence_findings(diagrams: dict[str, str], modules: dict[str, tuple[str, str]]) -> list[str]:
    """diagrams: file name -> PlantUML text; modules: path -> (class name, source). Messages whose call is absent
    from the caller's class. Callers without a module in `modules` are skipped (not generated or not in scope).

    A page's message to itself, `Page -> Page : render()` after an action, is met by st.rerun(): the module rules
    make every page rerun after a change and Streamlit's rerun is what calls render() again. Without this, every
    page that followed the rules got a warning in the final P4 review (7 of 7 pages in the December 2026 browser
    journey), which buried real findings."""
    by_class = {class_name: (path, source) for path, (class_name, source) in modules.items()}
    found = []
    for name, text in sorted(diagrams.items()):
        for caller, callee, method in sequence_messages(text):
            if caller not in by_class:
                continue
            path, source = by_class[caller]
            called = _called_names(source, caller)
            if called is not None and caller == callee and method == "render" and "rerun" in called:
                continue  # a Streamlit page redraws itself with st.rerun() (UI_MODULE_RULES require it after an action)
            if called is not None and method not in called:
                found.append(f"{name}: {caller} -> {callee}.{method}() is not called in {path}")
    return list(dict.fromkeys(found))
