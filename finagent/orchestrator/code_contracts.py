"""Contract check: calls to the project's own classes must match their real constructors.

A generated module can only see the other modules through its context. When it guesses a constructor wrong (in
Trial #2 InvoiceLine raised ValidationError("message") while the class needs (field, message)), the mistake is a
TypeError at run time, found only when a user enters invalid data. This check finds it statically, before review:

  constructors(sources)        -> class name -> Constructor, from the accepted or approved project sources
                                  (an explicit __init__, a dataclass's fields, or an exception without __init__)
  contract_problems(source, c) -> one sentence per call to an imported project class whose positional or keyword
                                  arguments cannot match that constructor

Only what is certain is reported: classes with an unknown base, *args/**kwargs, star-arguments in the call or a
decorator other than dataclass are skipped. Parses only; never imports or runs the code.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

KNOWN_BASES = {"object", "Exception", "ValueError", "LookupError", "KeyError", "RuntimeError", "TypeError"}


@dataclass(frozen=True)
class Constructor:
    """What a class accepts when it is called."""

    name: str
    module: str
    positional: tuple[str, ...] = ()           # parameters that may be given by position, in order
    required: frozenset[str] = frozenset()     # parameters without a default
    keywords: frozenset[str] = frozenset()     # every name that may be given as a keyword
    open_ended: bool = False                   # *args or **kwargs: anything goes
    signature: str = ""

    def problem(self, call: ast.Call) -> str | None:
        if self.open_ended or any(isinstance(a, ast.Starred) for a in call.args) \
                or any(k.arg is None for k in call.keywords):
            return None
        given_positional = len(call.args)
        given_keywords = [k.arg for k in call.keywords if k.arg]
        if given_positional > len(self.positional):
            return (f"{self.name}(...) is called with {given_positional} positional argument(s), but its constructor "
                    f"is {self.name}{self.signature}")
        unknown = [k for k in given_keywords if k not in self.keywords]
        if unknown:
            return (f"{self.name}(...) is called with unknown keyword argument(s) {', '.join(unknown)}; its "
                    f"constructor is {self.name}{self.signature}")
        covered = set(self.positional[:given_positional]) | set(given_keywords)
        missing = sorted(self.required - covered, key=lambda n: (self.positional + (n,)).index(n))
        if missing:
            return (f"{self.name}(...) is called without {', '.join(missing)}; its constructor is "
                    f"{self.name}{self.signature}")
        return None


def _from_init(node: ast.ClassDef, init: ast.FunctionDef, module: str) -> Constructor:
    args = init.args
    params = [a.arg for a in [*args.posonlyargs, *args.args]][1:]       # without self
    defaults = len(args.defaults)
    required = set(params[:len(params) - defaults] if defaults else params)
    required |= {a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is None}
    keywords = {a.arg for a in args.args[1:]} | {a.arg for a in args.kwonlyargs}
    signature = "(" + ast.unparse(args).split(",", 1)[-1].strip() + ")" if params or args.kwonlyargs else "()"
    if signature.startswith("(self"):
        signature = "()"
    return Constructor(node.name, module, tuple(params), frozenset(required), frozenset(keywords),
                       args.vararg is not None or args.kwarg is not None, signature)


def _from_dataclass(node: ast.ClassDef, module: str) -> Constructor:
    params, required, shown = [], set(), []
    for child in node.body:
        if not (isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name)):
            continue
        annotation = ast.unparse(child.annotation)
        if annotation.startswith(("ClassVar", "typing.ClassVar")):
            continue
        value = child.value
        if isinstance(value, ast.Call) and ast.unparse(value.func) in ("field", "dataclasses.field"):
            init = next((k.value for k in value.keywords if k.arg == "init"), None)
            if isinstance(init, ast.Constant) and init.value is False:
                continue
            has_default = any(k.arg in ("default", "default_factory") for k in value.keywords)
        else:
            has_default = value is not None
        params.append(child.target.id)
        if not has_default:
            required.add(child.target.id)
        default = ast.unparse(value) if value is not None and not isinstance(value, ast.Call) else "..."
        shown.append(f"{child.target.id}: {annotation}" + (f" = {default}" if has_default else ""))
    return Constructor(node.name, module, tuple(params), frozenset(required), frozenset(params), False,
                       "(" + ", ".join(shown) + ")")


def _constructor(node: ast.ClassDef, module: str) -> Constructor | None:
    decorators = [ast.unparse(d).split("(")[0] for d in node.decorator_list]
    if any(d not in ("dataclass", "dataclasses.dataclass") for d in decorators):
        return None
    bases = [ast.unparse(b) for b in node.bases]
    if any(b not in KNOWN_BASES for b in bases):
        return None                                   # Enum, ABC, another project class: not certain
    init = next((c for c in node.body if isinstance(c, ast.FunctionDef) and c.name == "__init__"), None)
    if init is not None:
        return _from_init(node, init, module)
    if decorators:
        return _from_dataclass(node, module)
    if any(b != "object" for b in bases):             # an exception without __init__ takes any arguments
        return Constructor(node.name, module, open_ended=True)
    return Constructor(node.name, module, signature="()")


def constructors(sources: dict[str, str]) -> dict[str, Constructor]:
    """Class name -> constructor, for every top-level class of the given modules (path -> source)."""
    found: dict[str, Constructor] = {}
    for path, source in sources.items():
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        module = "src." + path.removeprefix("src/").removesuffix(".py").replace("/", ".")
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                constructor = _constructor(node, module)
                if constructor is not None:
                    found[node.name] = constructor
    return found


def contract_problems(source: str, known: dict[str, Constructor]) -> list[str]:
    """Calls in `source` to project classes it imports whose arguments cannot match the real constructor."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    imported: dict[str, Constructor] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("src."):
            for alias in node.names:
                constructor = known.get(alias.name)
                if constructor is not None and constructor.module == node.module:
                    imported[alias.asname or alias.name] = constructor
    problems: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in imported:
            problem = imported[node.func.id].problem(node)
            if problem and (node.lineno, problem) not in problems:
                problems.append((node.lineno, problem))
    return [f"line {line}: {problem}" for line, problem in sorted(problems)]


# ---------- review notes: likely defects a reviewer would flag (Trial #2 evidence) ----------

_REQ_ID = re.compile(r"\bREQ-\d{3}\b")
_PAGE_METHODS = ("render", "run", "main", "show", "page")


_RENDERS = {"title", "header", "subheader", "dataframe", "table", "metric", "form", "button", "download_button",
            "text_input", "text_area", "selectbox", "multiselect", "date_input", "number_input", "checkbox", "radio",
            "columns", "tabs", "expander", "bar_chart", "line_chart", "area_chart", "markdown", "write", "caption"}
PROBE_LIMIT = 4        # getattr/hasattr calls from which a module is guessing names (approved Trial #2 code: <= 3)


def _docstring_nodes(tree: ast.Module) -> set[int]:
    """String constants that are documentation: docstrings and bare string statements (attribute docstrings)."""
    return {id(node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)}


def _renders(function: ast.FunctionDef) -> bool:
    """Whether a method draws page content itself (widgets, tables, headings), not only messages."""
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in _RENDERS
               and isinstance(n.func.value, (ast.Name, ast.Attribute)) for n in ast.walk(function))


_INPUTS = {"text_input", "number_input", "text_area", "selectbox", "multiselect", "date_input", "radio", "checkbox",
           "slider", "file_uploader"}
_FIXED_DECIMALS = re.compile(r"^\.[0-2]f$")        # amounts (:.2f, :.0f), not :,.2f; rates (:.6f) are fine


def _streamlit_call(node: ast.AST, names: set[str]) -> bool:
    """st.<name>(...) for one of `names` (not st.sidebar.<name> or a column's <name>)."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in names
            and isinstance(node.func.value, ast.Name) and node.func.value.id in ("st", "streamlit"))


def _unsorted_bar_charts(tree: ast.Module) -> list[int]:
    """st.bar_chart calls without sort=: Streamlit then orders the categories alphabetically (Trial #2: the aging
    buckets came out as 1-30, 31-60, 61-90, Current, Over 90)."""
    return sorted({n.lineno for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "bar_chart"
                   and not any(k.arg == "sort" for k in n.keywords)})


def _amounts_without_separators(tree: ast.Module) -> list[int]:
    """f-string or format() fields like {amount:.2f}: no thousands separator (percentages, '...%', excepted)."""
    lines = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            parts = node.values
            for index, part in enumerate(parts):
                if not (isinstance(part, ast.FormattedValue) and isinstance(part.format_spec, ast.JoinedStr)):
                    continue
                spec = "".join(v.value for v in part.format_spec.values if isinstance(v, ast.Constant))
                after = parts[index + 1] if index + 1 < len(parts) else None
                percent = isinstance(after, ast.Constant) and str(after.value).lstrip().startswith("%")
                if _FIXED_DECIMALS.match(spec) and not percent:
                    lines.add(node.lineno)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "format"
              and len(node.args) == 2 and isinstance(node.args[1], ast.Constant)
              and isinstance(node.args[1].value, str) and _FIXED_DECIMALS.match(node.args[1].value)):
            lines.add(node.lineno)
    return sorted(lines)


def _entry_page_inputs(tree: ast.Module) -> list[int]:
    """In an entry module that hands pages to other UI objects (st.set_page_config, then self.<page>.render...()):
    inputs drawn on the page instead of the sidebar. The page draws its own inputs; one in the entry module too
    shows the input twice (Trial #2: a second invoice search box that only worked once). A one-page app, whose
    entry module is the page (Trial #1), is not affected."""
    if not any(_streamlit_call(n, {"set_page_config"}) for n in ast.walk(tree)):
        return []
    dispatches = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                     and n.func.attr.startswith(_PAGE_METHODS) and isinstance(n.func.value, ast.Attribute)
                     and isinstance(n.func.value.value, ast.Name) and n.func.value.value.id == "self"
                     for n in ast.walk(tree))
    if not dispatches:
        return []
    in_sidebar: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.With) and any(
                ast.unparse(item.context_expr) in ("st.sidebar", "streamlit.sidebar") for item in node.items):
            in_sidebar |= {id(n) for n in ast.walk(node)}
    return sorted({n.lineno for n in ast.walk(tree) if _streamlit_call(n, _INPUTS) and id(n) not in in_sidebar})


def review_notes(source: str, layer: str = "") -> list[str]:
    """Likely defects in one module that the reviewer would otherwise have to find by reading it:
    requirement IDs in text the user sees, guessed attribute names, UI actions no widget triggers, deprecated
    Streamlit arguments, bar charts in alphabetical instead of meaningful order, amounts without thousands
    separators, and page inputs drawn by the entry module. Not proof of a bug (so the reviewer decides), but each
    one was a real defect in Trial #2."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    notes: list[str] = []
    docstrings = _docstring_nodes(tree)
    lines = sorted({node.lineno for node in ast.walk(tree)
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
                    and _REQ_ID.search(node.value)})
    if lines:
        notes.append(f"text shown to users names requirement IDs (lines {', '.join(map(str, lines[:6]))}); keep "
                     "REQ-### in docstrings only")
    probes = sorted({node.lineno for node in ast.walk(tree)
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                     and node.func.id in ("getattr", "hasattr") and node.args
                     and not (isinstance(node.args[0], ast.Name) and node.args[0].id in ("st", "streamlit"))})
    if len(probes) >= PROBE_LIMIT:
        notes.append(f"probes attributes with getattr/hasattr (lines {', '.join(map(str, probes[:6]))}); use the "
                     "exact API of the classes instead of guessing names")
    if layer == "ui":
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            methods = [m for m in node.body if isinstance(m, ast.FunctionDef)]
            referenced = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
            pages = [m for m in methods if not m.name.startswith("_") and _renders(m)]
            unused = [m.name for m in methods if not m.name.startswith("_") and m not in pages
                      and not m.name.startswith(_PAGE_METHODS) and m.name not in referenced]
            if unused and pages:
                notes.append(f"{node.name}: no widget on its pages calls {', '.join(unused)}; every user action "
                             "needs a form or button")
            elif unused:
                notes.append(f"{node.name} has actions ({', '.join(unused[:4])}) but no page method that shows "
                             "them to the user")
        if "use_container_width" in source:
            notes.append("use_container_width is deprecated in the installed Streamlit; use width='stretch'")
        charts = _unsorted_bar_charts(tree)
        if charts:
            notes.append(f"st.bar_chart without sort= (lines {', '.join(map(str, charts[:6]))}) shows the categories "
                         "alphabetically; pass rows with x=, y= and sort=False in a meaningful order")
        plain = _amounts_without_separators(tree)
        if plain:
            notes.append(f"numbers formatted without thousands separators (lines {', '.join(map(str, plain[:6]))}); "
                         "use {amount:,.2f} in text and NumberColumn(format='%,.2f') in tables")
        inputs = _entry_page_inputs(tree)
        if inputs:
            notes.append(f"the entry module draws inputs on the page (lines {', '.join(map(str, inputs[:6]))}); "
                         "keep shared inputs in the sidebar and let each page draw its own, so none appears twice")
    return notes
