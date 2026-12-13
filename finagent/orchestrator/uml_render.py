"""UML diagrams for the interface (Blueprint render_uml; professor: "the diagrams must be visible to the developer,
ideally rendered in the interface").

model_diagrams(model)  PlantUML text computed from the canonical design/model.json: the use case diagram, the class
                       diagram and the architecture (components and deployment nodes). Computed, never stored, so it
                       always matches the model (Blueprint v2.0: one canonical file, everything else rendered).
render_svg(source)     the diagram as SVG with the locally installed PlantUML (`brew install plantuml`), or None and
                       a reason. Never through a web service: the design never leaves the computer.

Safety: the PlantUML text of sequence diagrams comes from the model, so it is treated as untrusted. !include,
!import and similar preprocessor lines are removed; PlantUML runs with its SANDBOX security profile (no file or URL
access), under the same macOS sandbox as generated code (no network, no reading of the home folder, writing only in
a temporary folder), with a minimal environment and a timeout. Results are cached in memory by content hash.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from finagent.artifacts.design import DesignModel
from finagent.orchestrator.sandbox import SANDBOX_EXEC, sandbox_enabled, sandbox_profile

RENDER_TIMEOUT = 40
MAX_SOURCE_CHARS = 200_000
PREPROCESSOR = re.compile(r"^\s*!(include\w*|import|pragma|theme|define\w*\s+\w*url)\b.*$", re.IGNORECASE | re.MULTILINE)
LAYERS = ("ui", "service", "repository", "domain")
WIDE_CLASS_COUNT = 15
ARROWS = {"association": "-->", "aggregation": "o--", "composition": "*--", "inheritance": "--|>",
          "realization": "..|>", "dependency": "..>"}


def plantuml_path() -> str | None:
    return shutil.which("plantuml") or next((p for p in ("/opt/homebrew/bin/plantuml", "/usr/local/bin/plantuml")
                                              if Path(p).is_file()), None)


def _q(text: str) -> str:
    """A label inside double quotes: no quote or line break can end it early."""
    return " ".join(str(text).replace('"', "'").split())


def _alias(element_id: str) -> str:
    return re.sub(r"\W", "_", element_id)


def _member(text: str) -> str:
    return " ".join(str(text).replace("{", "(").replace("}", ")").split())


def use_case_diagram(model: DesignModel) -> str | None:
    if not model.use_cases:
        return None
    lines = ["@startuml", "left to right direction", "skinparam shadowing false", "skinparam packageStyle rectangle"]
    lines += [f'actor "{_q(a.name)}" as {_alias(a.id)}' + (" <<system>>" if a.kind == "system" else "")
              for a in model.actors]
    lines.append(f'rectangle "{_q(model.project)}" {{')
    lines += [f'  usecase "{_q(u.id)}: {_q(u.name)}" as {_alias(u.id)}' for u in model.use_cases]
    lines.append("}")
    known = {a.id for a in model.actors}
    lines += [f"{_alias(actor)} --> {_alias(u.id)}" for u in model.use_cases for actor in u.actors if actor in known]
    return "\n".join(lines + ["@enduml"])


def class_diagram(model: DesignModel) -> str | None:
    if not model.classes:
        return None
    lines = ["@startuml", "skinparam shadowing false", "skinparam classAttributeIconSize 0", "hide empty members"]
    if len(model.classes) > WIDE_CLASS_COUNT:     # one column per layer: a large model stays readable (not 8000 px wide)
        lines.append("left to right direction")
    by_layer: dict[str, list] = {}
    for design_class in model.classes:
        by_layer.setdefault(design_class.layer, []).append(design_class)
    for layer in sorted(by_layer, key=lambda name: LAYERS.index(name) if name in LAYERS else len(LAYERS)):
        lines.append(f'package "{_q(layer)}" {{')
        for c in by_layer[layer]:
            keyword = {"enum": "enum", "interface": "interface", "abstract": "abstract class"}.get(c.kind, "class")
            lines.append(f"  {keyword} {c.name} {{")
            if c.kind == "enum":
                lines += [f"    {_member(v)}" for v in c.values]
            lines += [f"    {_member(a.name)} : {_member(a.type)}" for a in c.attributes]
            lines += [f"    {_member(m.name)}({', '.join(_member(p.name) for p in m.params)}) : {_member(m.returns)}"
                      for m in c.methods]
            lines.append("  }")
        lines.append("}")
    names = {c.id: c.name for c in model.classes}
    for r in model.relations:
        if r.source not in names or r.target not in names:
            continue
        left = f' "{_q(r.source_multiplicity)}"' if r.source_multiplicity else ""
        right = f' "{_q(r.target_multiplicity)}"' if r.target_multiplicity else ""
        label = f" : {_q(r.label)}" if r.label else ""
        lines.append(f"{names[r.source]}{left} {ARROWS.get(r.kind, '-->')}{right} {names[r.target]}{label}")
    return "\n".join(lines + ["@enduml"])


def architecture_diagram(model: DesignModel) -> str | None:
    if not model.components and not model.deployment:
        return None
    lines = ["@startuml", "skinparam shadowing false"]
    placed = set()
    components = {c.id: c for c in model.components}
    for node in model.deployment:
        lines.append(f'node "{_q(node.name)}" as {_alias(node.id)} {{')
        for component_id in node.runs:
            if component_id in components and component_id not in placed:
                lines.append(f'  component "{_q(components[component_id].name)}" as {_alias(component_id)}')
                placed.add(component_id)
        lines.append("}")
    lines += [f'component "{_q(c.name)}" as {_alias(c.id)}' for c in model.components if c.id not in placed]
    lines += [f"{_alias(c.id)} ..> {_alias(d)}" for c in model.components for d in c.depends_on if d in components]
    return "\n".join(lines + ["@enduml"])


def model_diagrams(model: DesignModel) -> dict[str, str]:
    """Title -> PlantUML, for the diagrams the model defines (computed, in a fixed order)."""
    diagrams = {"Use cases": use_case_diagram(model), "Classes": class_diagram(model),
                "Architecture and deployment": architecture_diagram(model)}
    return {title: text for title, text in diagrams.items() if text}


def safe_source(source: str) -> str:
    """The diagram without preprocessor lines that could read files or URLs."""
    return PREPROCESSOR.sub("' (removed)", source)


@lru_cache(maxsize=256)
def _render(digest: str, source: str) -> tuple[str | None, str | None]:
    executable = plantuml_path()
    if executable is None:
        return None, "PlantUML is not installed (brew install plantuml); the diagram source is shown instead"
    with tempfile.TemporaryDirectory(prefix="finagent-uml-") as folder:
        work = Path(folder).resolve()
        command = [executable, "-tsvg", "-pipe", "-charset", "UTF-8", "-nometadata"]
        if sandbox_enabled():
            command = [str(SANDBOX_EXEC), "-p", sandbox_profile(work, [], Path.home()), *command]
        env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", "HOME": str(work), "LANG": "en_US.UTF-8",
               "PLANTUML_SECURITY_PROFILE": "SANDBOX",
               "JAVA_TOOL_OPTIONS": f"-Djava.io.tmpdir={work} -Djava.awt.headless=true -Duser.home={work}"}
        try:
            done = subprocess.run(command, input=source.encode("utf-8"), capture_output=True, cwd=work, env=env,
                                  timeout=RENDER_TIMEOUT, check=False)
        except subprocess.TimeoutExpired:
            return None, f"rendering took longer than {RENDER_TIMEOUT} seconds"
        except OSError as exc:
            return None, f"PlantUML could not be started: {exc}"
    svg = done.stdout.decode("utf-8", errors="replace")
    start = svg.find("<svg")
    if start < 0:
        detail = done.stderr.decode("utf-8", errors="replace").strip().splitlines()
        return None, "PlantUML could not render this diagram" + (f": {detail[-1][:200]}" if detail else "")
    svg = svg[start:]
    if "Syntax Error" in svg or "syntax error" in svg.lower()[:4000]:
        return svg, "PlantUML reported a syntax error in this diagram (shown in the image)"
    return svg, None


def render_svg(source: str) -> tuple[str | None, str | None]:
    """(SVG text or None, problem or None). Same source, same result: cached in memory for the session."""
    if len(source) > MAX_SOURCE_CHARS:
        return None, "the diagram is too large to render"
    cleaned = safe_source(source)
    return _render(hashlib.sha256(cleaned.encode("utf-8")).hexdigest(), cleaned)


SYNTAX_LINE = re.compile(r"\(line (\d+)\)")


def syntax_problem(source: str) -> str | None:
    """Where PlantUML found a syntax error ("line N: <that line>"), or None: the diagram is fine, or PlantUML could
    not check it (not installed, too slow), which is not a syntax error. Uses the same sandboxed render and cache as
    the design page, so the check costs nothing extra when the page later draws the diagram."""
    svg, problem = render_svg(source)
    if not problem or "syntax error" not in problem.lower():
        return None
    found = SYNTAX_LINE.search(re.sub(r"<[^>]+>", " ", svg or ""))
    if not found:
        return "an unknown line"
    number = int(found.group(1))
    lines = source.splitlines()          # safe_source keeps the line count, so the number points into the source
    shown = lines[number - 1].strip() if 0 < number <= len(lines) else ""
    return f"line {number}" + (f": {shown[:120]}" if shown else "")
