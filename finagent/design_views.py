"""Human-readable P2 design review: HTML builders (WP4 Step 2b-5A-2).

Pure functions over DesignReview, DesignComparison and DesignModel from
finagent/artifacts/design_compare.py. They never compute comparisons themselves
and never invent content: every line comes from the validated model, the
comparison or the designer's saved rationale. All agent text is HTML-escaped.
Styling reuses the review classes in finagent/ui/theme.py (fa-req cards, chips,
version labels, labels and lists); no new CSS is needed.
"""
from __future__ import annotations

import html
from collections import Counter
from typing import Any

from finagent.artifacts.design import DesignClass, DesignModel
from finagent.artifacts.design_compare import GROUP_LABELS, GROUP_ORDER, DesignComparison, DesignReview, ElementChange

KIND_LABELS = {"added": "ADDED", "modified": "MODIFIED", "removed": "REMOVED", "unchanged": "UNCHANGED"}
GROUP_SINGULAR = {
    "class": "class", "relation": "relation", "use_case": "use case", "actor": "actor",
    "component": "component", "node": "deployment node", "behavior": "behaviour diagram",
}
LAYER_ORDER = ("ui", "service", "domain", "repository")
LEGACY_RATIONALE = ("No rationale was saved for this design. Designs proposed before rationale files were "
                    "introduced have none; the class responsibilities below still explain each class.")


def _e(value: Any) -> str:
    return html.escape(str(value))


def _chip(text: str, kind: str | None = None) -> str:
    css = f"fa-chip fa-chip-{kind}" if kind else "fa-chip"
    return f'<span class="{css}">{_e(text)}</span>'


def _pill(kind: str) -> str:
    return f'<span class="fa-change fa-change-{kind}">{KIND_LABELS[kind]}</span>'


def _tag(text: str) -> str:
    """Neutral tag for a class kind, layer or element group."""
    return f'<span class="fa-change fa-change-unchanged">{_e(text)}</span>'


def _count(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def section_title(title: str, count: int | None = None) -> str:
    badge = f' <span class="fa-count">{count}</span>' if count is not None else ""
    return f'<div class="fa-section-title">{_e(title)}{badge}</div>'


# ---------- header, rationale, overview ----------

def design_header(review: DesignReview) -> str:
    """Title and version labels; never mixes the approved design with the proposal."""
    comparison = review.comparison
    if comparison is not None:
        proposed = (f'<span class="fa-version fa-version-proposed">Proposed v{_e(comparison.proposed_version)}'
                    ' · in review</span>')
        if comparison.is_initial:
            versions = proposed + '<span class="fa-muted">First design proposal, no approved design yet</span>'
        else:
            versions = (f'<span class="fa-version fa-version-approved">Approved v{_e(comparison.approved_version)}</span>'
                        f'<span class="fa-arrow">→</span>{proposed}')
        title, model = "Design review", review.proposed
    elif review.approved is not None:
        version = review.approved_version if review.approved_version is not None else review.approved.version
        versions = f'<span class="fa-version fa-version-approved">Approved v{_e(version)}</span>'
        title, model = "Approved design", review.approved
    else:
        return ""
    project = f'<div class="fa-summary-note">Project: {_e(model.project)}</div>' if model else ""
    return (f'<div class="fa-review-head"><div class="fa-review-title">{title}</div>'
            f'<div class="fa-review-versions">{versions}</div></div>{project}')


def rationale_block(text: str | None, title: str = "Designer rationale") -> str:
    """The designer's own explanation, as paragraphs; an honest note when none was saved."""
    if text:
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        body = "".join(f'<div class="fa-req-statement">{_e(p).replace(chr(10), "<br>")}</div>' for p in paragraphs)
    else:
        body = f'<div class="fa-muted">{_e(LEGACY_RATIONALE)}</div>'
    return f'<div class="fa-req"><div class="fa-label">{_e(title)}</div>{body}</div>'


def overview_html(model: DesignModel) -> str:
    """Counts and structure taken directly from the model."""
    counts = [
        _count(len(model.classes), "class", "classes"),
        _count(len(model.relations), "relation", "relations"),
        _count(len(model.use_cases), "use case", "use cases"),
        _count(len(model.actors), "actor", "actors"),
        _count(len(model.components), "component", "components"),
        _count(len(model.deployment), "deployment node", "deployment nodes"),
        _count(len(model.behavior), "behaviour diagram", "behaviour diagrams"),
    ]
    facts = []
    layers = Counter(c.layer for c in model.classes)
    if layers:
        facts.append("Layers: " + " · ".join(f"{layers[layer]} {layer}" for layer in LAYER_ORDER if layers[layer]))
    names = {c.id: c.name for c in model.components}
    for component in model.components:
        if component.depends_on:
            facts.append(f"{component.name} depends on {_join([names.get(d, d) for d in component.depends_on])}")
    for node in model.deployment:
        if node.runs:
            facts.append(f"{node.name} runs {_join([names.get(c, c) for c in node.runs])}")
    items = "".join(f"<li>{_e(fact)}</li>" for fact in facts)
    return (section_title("Architecture at a glance")
            + f'<div class="fa-summary">{"".join(_chip(c) for c in counts)}</div>'
            + (f'<ul class="fa-list">{items}</ul>' if items else ""))


# ---------- changes ----------

def change_summary_html(comparison: DesignComparison) -> str:
    totals = comparison.counts()
    lines = [f'<div class="fa-summary">{"".join(_chip(f"{totals[k]} {k}", k) for k in totals)}</div>']
    for group in GROUP_ORDER:
        counts = comparison.counts(group)
        if not sum(counts.values()):
            continue
        chips = "".join(_chip(f"{counts[k]} {k}", k) for k in counts if counts[k])
        lines.append(f'<div class="fa-summary"><span class="fa-diff-label">{_e(GROUP_LABELS[group])}:</span>{chips}</div>')
    if not comparison.is_initial and not comparison.has_changes:
        lines.append('<div class="fa-summary-note">No differences from the approved design.</div>')
    return "".join(lines)


def _detail_class(line: str) -> str:
    lowered = line.lower()
    if "removed" in lowered and "added" not in lowered:
        return ' class="fa-removed"'
    if "added" in lowered and "removed" not in lowered:
        return ' class="fa-added"'
    return ""


def _signature(method: dict[str, Any]) -> str:
    params = ", ".join(f"{p['name']}: {p['type']}" for p in method.get("params", []))
    return f"{method['name']}({params}) -> {method.get('returns', 'None')}"


def _facts(group: str, data: dict[str, Any]) -> list[str]:
    """Readable facts about one element, from its model data."""
    if group == "class":
        facts = [f"{data.get('kind', 'class')} in the {data.get('layer', 'domain')} layer"]
        facts += [f"attribute {a['name']}: {a['type']}" for a in data.get("attributes", [])]
        facts += [f"method {_signature(m)}" for m in data.get("methods", [])]
        if data.get("values"):
            facts.append("values: " + ", ".join(data["values"]))
        if data.get("rationale"):
            facts.append(f"responsibility: {data['rationale']}")
        if data.get("traces"):
            facts.append("implements: " + ", ".join(data["traces"]))
        return facts
    facts = []
    for key, value in data.items():
        if key in ("id", "name") or value in (None, "", []):
            continue
        label = key.replace("_", " ")
        facts.append(f"{label}: {', '.join(map(str, value)) if isinstance(value, list) else value}")
    return facts


def change_card(change: ElementChange, approved_version: int | None = None) -> str:
    """One added, modified or removed element, with the engine's detail lines."""
    key = "REL" if change.group == "relation" else change.key
    head = (f'<div class="fa-req-head"><span class="fa-req-id">{_e(key)}</span>'
            f'<span class="fa-req-title">{_e(change.label)}</span>'
            f'<span class="fa-req-pills">{_tag(GROUP_SINGULAR[change.group])}{_pill(change.kind)}</span></div>')
    if change.kind == "modified":
        rows = "".join(f"<li{_detail_class(line)}>{_e(line)}</li>" for line in change.details)
        body = f'<div class="fa-label">What changes</div><ul class="fa-diff-list">{rows}</ul>'
    else:
        data = change.after if change.kind == "added" else change.before
        facts = "".join(f"<li>{_e(fact)}</li>" for fact in _facts(change.group, data or {}))
        body = f'<ul class="fa-list">{facts}</ul>' if facts else ""
        if change.kind == "removed":
            where = f"approved v{approved_version}" if approved_version is not None else "the approved design"
            body += (f'<div class="fa-muted">Still part of {_e(where)} until you approve this proposal; '
                     'approving removes it from the design.</div>')
    return f'<div class="fa-req fa-req-{change.kind}" title="{_e(change.label)}">{head}{body}</div>'


def class_card(design_class: DesignClass, kind: str | None = None, collapsible: bool = True) -> str:
    """A class with its responsibility, attributes, methods, implemented requirements and module."""
    tags = _tag(design_class.layer) + (_tag(design_class.kind) if design_class.kind != "class" else "")
    head = (f'<div class="fa-req-head"><span class="fa-req-id">{_e(design_class.id)}</span>'
            f'<span class="fa-req-title">{_e(design_class.name)}</span>'
            f'<span class="fa-req-pills">{tags}{_pill(kind) if kind else ""}</span></div>')
    parts = [f'<div class="fa-req-statement">{_e(design_class.rationale)}</div>' if design_class.rationale
             else '<div class="fa-muted">No responsibility statement given.</div>']
    if design_class.attributes:
        items = "".join(f"<li>{_e(a.name)}: {_e(a.type)}</li>" for a in design_class.attributes)
        parts.append(f'<div class="fa-label">Attributes</div><ul class="fa-list">{items}</ul>')
    if design_class.methods:
        items = "".join(
            f"<li>{_e(m.signature())}"
            + (f' <span class="fa-muted">({_e(", ".join(m.traces))})</span>' if m.traces else "") + "</li>"
            for m in design_class.methods)
        parts.append(f'<div class="fa-label">Methods</div><ul class="fa-list">{items}</ul>')
    if design_class.values:
        parts.append(f'<div class="fa-label">Values</div><div class="fa-muted">{_e(", ".join(design_class.values))}</div>')
    implements = ", ".join(design_class.traces) or "no requirements"
    parts.append(f'<div class="fa-muted">Implements: {_e(implements)} · Module: {_e(design_class.module_path)}</div>')
    css = f"fa-req fa-req-{kind or 'neutral'}"
    label = _e(f"{design_class.id} {design_class.name}")
    if collapsible:
        return f'<details class="{css}" title="{label}"><summary>{head}</summary>{"".join(parts)}</details>'
    return f'<div class="{css}" title="{label}">{head}{"".join(parts)}</div>'


# ---------- traceability and impact ----------

def traceability_html(comparison: DesignComparison) -> str:
    """Requirement -> design elements, with gaps and unknown references clearly marked."""
    if not comparison.coverage:
        return '<div class="fa-muted">No approved requirements were found, so traceability cannot be checked.</div>'
    total = len(comparison.coverage)
    traced = total - len(comparison.untraced_requirements)
    chips = [_chip(f"{traced} of {total} requirements traced", "added")]
    if comparison.untraced_requirements:
        chips.append(_chip(f"{len(comparison.untraced_requirements)} without a design element", "removed"))
    if comparison.unknown_requirements:
        chips.append(_chip(f"{len(comparison.unknown_requirements)} unknown reference(s)", "removed"))
    rows = "".join(
        f'<li><span class="fa-req-id">{_e(req)}</span> '
        + (_e(", ".join(elements)) if elements else '<span class="fa-chip fa-chip-removed">no design element</span>')
        + "</li>"
        for req, elements in comparison.coverage.items())
    parts = [f'<div class="fa-summary">{"".join(chips)}</div>', f'<ul class="fa-list">{rows}</ul>']
    if comparison.unknown_requirements:
        unknown = ", ".join(comparison.unknown_requirements)
        parts.append(f'<div class="fa-muted">The design refers to {_e(unknown)}, which '
                     f'{"is" if len(comparison.unknown_requirements) == 1 else "are"} not in the approved requirements.</div>')
    return "".join(parts)


def implications_html(lines: list[str]) -> str:
    if not lines:
        return ""
    items = "".join(f"<li>{_e(line)}</li>" for line in lines)
    return section_title("What happens after approval") + f'<ul class="fa-list">{items}</ul>'


def downstream_warning(names: list[str]) -> str:
    """Plain-text STALE warning for already-approved downstream artifacts; empty if none."""
    if not names:
        return ""
    return (f"Approving this design will mark the approved {_join(names)} as STALE. Nothing changes now; "
            "after approval they will need to be regenerated against the new design.")
