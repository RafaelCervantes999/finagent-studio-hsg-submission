"""Human-readable P2/P3 design view (WP4 Step 2b-5A-2; visual redesign December 2026).

HTML builders: pure functions over DesignReview, DesignComparison and DesignModel
from finagent/artifacts/design_compare.py. They never compute comparisons themselves
and never invent content: every line comes from the validated model, the comparison
or the designer's saved rationale. All agent text is HTML-escaped.
render_design(): arranges the builders in the Artifact tab for P2 and P3, which share
the design artifact and one layout:
  header -> (proposal) approved -> proposed summary -> architecture at a glance -> design rationale
  -> six accordions (traceability, use cases, classes & components, relations, behaviour, UML viewer)
  -> "Review or change a design element" -> technical details.
It only reads; approval stays in the existing review decision card. Styles: _DESIGN_CSS in finagent/ui/theme.py.
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter
from typing import Any, Literal

from pydantic import ValidationError

from finagent.artifacts.design import DesignClass, DesignModel
from finagent.artifacts.design_compare import (
    DESIGN_MODEL,
    GROUP_LABELS,
    GROUP_ORDER,
    DesignComparison,
    DesignReview,
    ElementChange,
    compare_designs,
    load_design_review,
)
from finagent.artifacts.workspace import Workspace
from finagent.ui.review_views import TECHNICAL_TITLE
from finagent.ui.state import rejected_version
from finagent.ui.theme import icon

KIND_LABELS = {"added": "ADDED", "modified": "MODIFIED", "removed": "REMOVED", "unchanged": "UNCHANGED"}
KIND_TITLES = {"modified": "Modified elements", "added": "Added elements", "removed": "Removed elements"}
GROUP_SINGULAR = {
    "class": "class", "relation": "relation", "use_case": "use case", "actor": "actor",
    "component": "component", "node": "deployment node", "behavior": "behaviour diagram",
}
LAYER_ORDER = ("ui", "service", "domain", "repository")
LEGACY_RATIONALE = ("No rationale was saved for this design. Designs proposed before rationale files were "
                    "introduced have none; the class responsibilities below still explain each class.")
NO_DESIGN = "No design yet. Once the requirements are approved, run the design phase to get a proposal."
# A proposal was made and rejected, and none was ever approved: NO_DESIGN would wrongly send the reader back to
# the requirements (December 2026 browser journey, P2 after Reject)
NO_APPROVED_DESIGN = ("No approved design yet: design v{version} was rejected. Run the phase again for a revised "
                      "proposal.")
INITIAL_NOTE = "Every element is new in this first proposal; the architecture overview below describes them."

# Architecture at a glance: model field, icon, singular and plural label
METRICS = (
    ("classes", "cube", "Class", "Classes"),
    ("relations", "network", "Relation", "Relations"),
    ("use_cases", "target", "Use case", "Use cases"),
    ("actors", "user", "Actor", "Actors"),
    ("components", "layers", "Component", "Components"),
    ("deployment", "server", "Deployment node", "Deployment nodes"),
    ("behavior", "flow", "Behaviour diagram", "Behaviour diagrams"),
)
# Classes & components: the groups classes are listed in (interfaces first by kind, then by layer)
CLASS_GROUPS = (("ui", "UI"), ("service", "Service"), ("domain", "Domain"), ("repository", "Repository"),
                ("interface", "Interface"))
CLASS_TYPES = {"ui": "UI", "service": "Service", "domain": "Domain class", "repository": "Repository"}
# The design diagrams computed from the model (finagent/orchestrator/uml_render.model_diagrams), by element group
STRUCTURAL_DIAGRAMS = (({"class", "relation"}, "Class diagram"), ({"use_case", "actor"}, "Use case diagram"),
                       ({"component", "node"}, "Architecture and deployment diagram"))
CHANGE_SIGNS = {"added": "+", "removed": "−", "modified": "~"}
VISIBLE_CHANGES = 8
VISIBLE_FACTS = 6          # list items shown per row of the element card; the rest fold
LEAD_VERBS = {"Added", "Removed", "Renamed", "Split", "Merged", "Moved", "Kept", "Introduced", "Replaced", "Changed",
              "Dropped", "Extracted", "Simplified", "Reused"}
ELEMENT_STEPS = (
    ("Select an element", "Choose a class, component, actor, use case, or another supported element"),
    ("Understand the element", "Review its role, responsibilities, relationships and design rationale"),
    ("Request a change", "Describe the modification you want to make"),
)
ELEMENT_TITLE = "Review or change a design element"
ELEMENT_SUBTITLE = "Select, review and, if needed, request a modification to a design element."
CHANGE_HELP = ("Describe what should change. The Designer prepares a new design proposal (one AI request) that you "
               "review and approve as usual; the approved design is never edited in place.")
CHANGE_DISABLED = "Enter a change description to continue."
# explain_design() fact keys -> the labels of the element card (unknown short keys keep their own name)
FACT_LABELS = {
    "Responsibility": "Purpose", "Description": "Purpose", "Requirements served": "Related requirements",
    "Requirements of the two classes": "Related requirements", "Methods": "Responsibilities",
    "Relations (dependencies)": "Relationships", "Use cases of the same requirements": "Related use cases",
    "Takes part in": "Related use cases", "Behaviour diagrams of the same requirements": "Related diagrams",
    "Behaviour diagram": "Related diagrams", "Classes implementing its requirements": "Implemented by",
    "Depends on": "Dependencies", "Runs on": "Runs on", "Runs": "Runs", "Actors": "Actors",
    "Code module": "Code module",
}
RATIONALE_PREFIX = "From the design rationale: "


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


def block_title(name: str, title: str, hint: str = "") -> str:
    """A section heading of the design view: icon, title and an optional muted hint."""
    extra = f'<span class="fa-block-hint">{_e(hint)}</span>' if hint else ""
    return f'<div class="fa-block-title">{icon(name)}<span>{_e(title)}</span>{extra}</div>'


def _short_list(items: list[str], limit: int) -> str:
    """Escaped, comma-joined items; past `limit` a "+N more" whose tooltip names them all."""
    if not items:
        return '<span class="fa-cell-muted">—</span>'
    shown = ", ".join(f'<span class="fa-nw">{_e(item)}</span>' for item in items[:limit])   # never "REQ-/001"
    if len(items) > limit:
        shown += f' <span class="fa-cell-muted" title="{_e(", ".join(items))}">+{len(items) - limit} more</span>'
    return shown


def requirement_titles(workspace: Workspace) -> dict[str, str]:
    """REQ id -> title from the approved requirements; empty when there are none (or they do not load)."""
    try:
        document = workspace.load_requirements()
    except (ValidationError, ValueError):
        return {}
    return {r.id: r.title for r in document.requirements} if document else {}


# ---------- header, overview, rationale ----------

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
        title, model, mark = "Design review", review.proposed, ("review", " fa-title-icon-review")
    elif review.approved is not None:
        version = review.approved_version if review.approved_version is not None else review.approved.version
        versions = f'<span class="fa-version fa-version-approved">Approved v{_e(version)}</span>'
        title, model, mark = "Approved design", review.approved, ("check", "")
    else:
        return ""
    project = f'<div class="fa-summary-note fa-design-sub">Project: {_e(model.project)}</div>' if model else ""
    badge = f'<span class="fa-title-icon{mark[1]}">{icon(mark[0])}</span>'
    return (f'<div class="fa-review-head"><div class="fa-review-title">{badge}<span>{title}</span></div>'
            f'<div class="fa-review-versions">{versions}</div></div>{project}')


def metric_cards_html(model: DesignModel, before: DesignModel | None = None) -> str:
    """Seven counts, each with its icon. With `before` (the approved design of a revision), each card also shows
    the approved count and the difference, e.g. "8 → 11 (+3)"; both numbers come from the two models."""
    cards = []
    for field, name, singular, plural in METRICS:
        count = len(getattr(model, field))
        delta, tone = "", ""
        if before is not None:
            previous = len(getattr(before, field))
            diff = count - previous
            if diff:
                delta = (f'<div class="fa-metric-delta fa-delta-{"up" if diff > 0 else "down"}">'
                         f'{previous} → {count} ({diff:+d})</div>')
                tone = " fa-metric-changed" if diff > 0 else " fa-metric-shrunk"
            else:
                delta = f'<div class="fa-metric-delta">{previous} → {count} (same count)</div>'
        cards.append(f'<div class="fa-metric{tone}"><div class="fa-metric-top"><span class="fa-metric-icon">'
                     f'{icon(name)}</span><span class="fa-metric-value">{count}</span></div>'
                     f'<div class="fa-metric-label">{singular if count == 1 else plural}</div>{delta}</div>')
    return f'<div class="fa-metrics-wrap"><div class="fa-metrics">{"".join(cards)}</div></div>'


def architecture_facts(model: DesignModel) -> list[tuple[str, str]]:
    """(icon, fact): the layers, component dependencies and deployment, straight from the model."""
    facts = []
    layers = Counter(c.layer for c in model.classes)
    if layers:
        facts.append(("layers", "Layers: " + " · ".join(f"{layers[layer]} {layer}" for layer in LAYER_ORDER
                                                        if layers[layer])))
    names = {c.id: c.name for c in model.components}
    for component in model.components:
        if component.depends_on:
            facts.append(("network", f"{component.name} depends on "
                                     f"{_join([names.get(d, d) for d in component.depends_on])}"))
    for node in model.deployment:
        if node.runs:
            facts.append(("server", f"{node.name} runs {_join([names.get(c, c) for c in node.runs])}"))
    return facts


def overview_html(model: DesignModel, before: DesignModel | None = None) -> str:
    """Architecture at a glance: the metric cards, then the layers and dependencies."""
    facts = "".join(f"<li>{icon(name)}<span>{_e(fact)}</span></li>" for name, fact in architecture_facts(model))
    hint = f"Compared with approved v{before.version}" if before is not None else ""
    return (block_title("layers", "Architecture at a glance", hint) + metric_cards_html(model, before)
            + (f'<ul class="fa-arch-facts">{facts}</ul>' if facts else ""))


def rationale_block(text: str | None, title: str = "Designer rationale") -> str:
    """The designer's own explanation, as paragraphs; an honest note when none was saved."""
    if text:
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        body = "".join(f'<div class="fa-req-statement">{_e(p).replace(chr(10), "<br>")}</div>' for p in paragraphs)
    else:
        body = f'<div class="fa-muted">{_e(LEGACY_RATIONALE)}</div>'
    return f'<div class="fa-req"><div class="fa-label">{_e(title)}</div>{body}</div>'


def _sentences(text: str) -> list[str]:
    """The rationale cut into short points: markdown bullets as they are; otherwise sentences and "(1) ..." items,
    and a very long sentence also at its semicolons. Only cuts and capitalises; never rewrites a word."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    bullets = [line for line in lines if re.match(r"^[-*•]\s+", line)]
    if len(bullets) >= 2:
        return [re.sub(r"^[-*•]\s+", "", line) for line in lines]
    flat = " ".join(lines)
    points = []
    for part in re.split(r"\s*\(\d+\)\s+|(?<=[.!?])\s+(?=[A-Z(\"'])", flat):
        part = part.strip()
        if not part:
            continue
        pieces = [p.strip() for p in part.split("; ")] if len(part) > 200 and "; " in part else [part]
        for piece in pieces:
            if not piece:
                continue
            piece = piece[0].upper() + piece[1:]
            points.append(piece if piece[-1] in ".!?:" else piece + ".")
    return points


def _bold_lead(point: str, names: list[str]) -> str:
    """The point escaped, with its leading concept in bold when it has one: a short "Topic:" prefix, a design
    element named first, or a leading change verb ("Removed ...")."""
    topic = re.match(r"^([^:()]{3,60}):\s", point)
    if topic and len(topic.group(1).split()) <= 6:
        lead = topic.group(1) + ":"
    else:
        lead = next((n for n in sorted(names, key=len, reverse=True)
                     if n and point.startswith(n) and not point[len(n):len(n) + 1].isalnum()), "")
        if not lead and point.split(" ", 1)[0] in LEAD_VERBS:
            lead = point.split(" ", 1)[0]
    if not lead:
        return _e(point)
    return f"<b>{_e(lead)}</b>{_e(point[len(lead):])}"


def rationale_points(text: str, names: list[str] | None = None) -> list[str]:
    """Short points (escaped HTML) derived from the saved rationale; no model call, no new wording."""
    return [_bold_lead(point, names or []) for point in _sentences(text)]


def _model_names(model: DesignModel | None) -> list[str]:
    if model is None:
        return []
    names = [e.name for group in (model.classes, model.use_cases, model.actors, model.components, model.deployment)
             for e in group]
    return names + [c.id for c in model.classes] + [u.id for u in model.use_cases]


def rationale_card(text: str | None, model: DesignModel | None = None, subtitle: str = "") -> str:
    """Design rationale: a white card with short points; the original text under "Read full rationale"."""
    head = (f'<div class="fa-rationale-head"><span class="fa-rationale-icon">{icon("lightbulb")}</span><div>'
            f'<div class="fa-rationale-title">Design rationale</div>'
            + (f'<div class="fa-rationale-sub">{_e(subtitle)}</div>' if subtitle else "") + "</div></div>")
    if not text:
        return f'<div class="fa-rationale">{head}<div class="fa-empty-note">{_e(LEGACY_RATIONALE)}</div></div>'
    points = "".join(f"<li>{point}</li>" for point in rationale_points(text, _model_names(model)))
    full = (f'<details class="fa-more"><summary>Read full rationale</summary>'
            f'{rationale_block(text, "Full rationale, as saved by the Designer")}</details>')
    return f'<div class="fa-rationale">{head}<ul class="fa-points">{points}</ul>{full}</div>'


# ---------- approved -> proposed ----------

def change_summary_html(comparison: DesignComparison) -> str:
    totals = comparison.counts()
    # a zero count is shown neutral: "0 removed" in red read as a problem (December 2026 UI review)
    lines = [f'<div class="fa-summary">{"".join(_chip(f"{totals[k]} {k}", k if totals[k] else None) for k in totals)}'
             '</div>']
    groups = []
    for group in GROUP_ORDER:
        counts = comparison.counts(group)
        if not sum(counts.values()):
            continue
        chips = "".join(_chip(f"{counts[k]} {k}", k) for k in counts if counts[k])
        groups.append(f'<div class="fa-group-label">{_e(GROUP_LABELS[group])}:</div><div class="fa-group-chips">{chips}</div>')
    if groups:
        lines.append(f'<div class="fa-groups">{"".join(groups)}</div>')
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


def _change_line(change: ElementChange) -> str:
    """One changed element in the summary: sign, name, group and (modified) its first differences."""
    detail = ""
    if change.kind == "modified" and change.details:
        shown = "; ".join(f"<span{_detail_class(d)}>{_e(d)}</span>" for d in change.details[:2])
        more = f" (+{len(change.details) - 2} more)" if len(change.details) > 2 else ""
        detail = f'<span class="fa-chg-detail">{shown}{_e(more)}</span>'
    return (f'<li class="fa-chg-{change.kind}"><span class="fa-chg-sign">{CHANGE_SIGNS[change.kind]}</span>'
            f'<span><span class="fa-chg-name">{_e(change.label)}</span>'
            f'<span class="fa-chg-group">{_e(GROUP_SINGULAR[change.group])}</span></span>{detail}</li>')


def _traces_of(data: dict[str, Any] | None) -> set[str]:
    if not data:
        return set()
    return set(data.get("traces", [])) | {t for m in data.get("methods", []) for t in m.get("traces", [])}


def affected_elements(comparison: DesignComparison, proposed: DesignModel,
                      approved: DesignModel | None) -> dict[str, list[str]]:
    """What the changed elements touch, from the two models only: the requirements they (or, for a relation, its
    two classes) trace, the use cases tracing those requirements or changed themselves, and the diagrams that change
    (behaviour diagrams changed, added or removed, and the diagrams drawn from a changed group)."""
    changed = [c for c in comparison.changes if c.kind != "unchanged"]
    classes = {c.id: c for model in (approved, proposed) if model is not None for c in model.classes}
    requirements: set[str] = set()
    for change in changed:
        requirements |= _traces_of(change.before) | _traces_of(change.after)
        if change.group == "relation":
            for data in (change.before, change.after):
                for end in ((data or {}).get("from"), (data or {}).get("to")):
                    if end in classes:
                        requirements |= set(classes[end].traces) | {t for m in classes[end].methods for t in m.traces}
    use_cases = [u.id for u in proposed.use_cases if requirements & set(u.traces)]
    use_cases += [c.key for c in changed if c.group == "use_case" and c.key not in use_cases]
    groups = {c.group for c in changed}
    diagrams = [title for members, title in STRUCTURAL_DIAGRAMS if groups & members]
    diagrams += [c.key for c in changed if c.group == "behavior"]
    return {"Requirements": sorted(requirements), "Use cases": use_cases, "Diagrams": diagrams}


def _outcomes(review: DesignReview) -> str:
    comparison = review.comparison
    lines = comparison.implications
    if comparison.is_initial and lines and all(line.startswith("New class ") for line in lines):
        approve = [f"P4 Code can then generate its {len(lines)} modules, one per class."]   # 11 near-identical lines
    else:
        approve = list(lines[:3])
        if len(lines) > 3:
            approve.append(f"and {len(lines) - 3} more module change(s), under \"All changes in detail\"")
    if review.downstream_stale:
        approve.append(f"The approved {_join(review.downstream_stale)} become STALE (see the warning below).")
    approve.insert(0, f"Proposed v{comparison.proposed_version} becomes the approved design.")
    if comparison.is_initial:
        reject = ("The proposal is set aside and no design is approved yet. Run the phase again; the Designer "
                  "receives your review comment.")
    else:
        reject = (f"Approved v{comparison.approved_version} stays the design and the proposal is set aside. Run the "
                  "phase again for a revision; the Designer receives your review comment.")
    items = "".join(f"<li>{_e(line)}</li>" for line in approve)
    return (f'<div class="fa-outcome fa-outcome-approve"><div class="fa-outcome-title">{icon("check")}If you approve'
            f'</div><ul class="fa-outcome-list">{items}</ul></div>'
            f'<div class="fa-outcome fa-outcome-reject"><div class="fa-outcome-title">{icon("close")}If you reject'
            f'</div>{_e(reject)}</div>')


def compare_card_html(review: DesignReview, phase_code: str = "P2") -> str:
    """The proposal at a glance: approved -> proposed, what changes, what it affects, what approve and reject do.
    A first proposal (nothing approved yet) says every element is new."""
    comparison, proposed = review.comparison, review.proposed
    target = "Proposed refined design" if phase_code == "P3" else "Proposed design"
    new = (f'<span class="fa-compare-side">{target}<span class="fa-version fa-version-proposed">'
           f'v{_e(comparison.proposed_version)} · in review</span></span>')
    totals = comparison.counts()
    if comparison.is_initial:
        head = f'{new}<span class="fa-compare-chips">{_chip(f"{totals["added"]} new elements", "added")}</span>'
        traced = len(comparison.coverage) - len(comparison.untraced_requirements)
        what = f'<div class="fa-summary-note">{_e(INITIAL_NOTE)}</div>'
        affect = (f'<dl class="fa-affect"><dt>Requirements</dt><dd>{traced} of {len(comparison.coverage)} traced</dd>'
                  '</dl>' if comparison.coverage else '<div class="fa-summary-note">No approved requirements found.</div>')
    else:
        old = (f'<span class="fa-compare-side">Current approved design<span class="fa-version fa-version-approved">'
               f'v{_e(comparison.approved_version)}</span></span>')
        chips = "".join(_chip(f"{totals[k]} {k}", k) for k in ("added", "modified", "removed") if totals[k])
        head = (f'{old}<span class="fa-compare-arrow">{icon("next")}</span>{new}'
                f'<span class="fa-compare-chips">{chips}</span>')
        changed = [c for c in comparison.changes if c.kind in CHANGE_SIGNS]
        if changed:
            order = {"added": 0, "modified": 1, "removed": 2}
            changed.sort(key=lambda c: (order[c.kind], GROUP_ORDER.index(c.group)))
            rows = "".join(_change_line(c) for c in changed[:VISIBLE_CHANGES])
            more = (f'<div class="fa-summary-note">and {len(changed) - VISIBLE_CHANGES} more, under '
                    '"All changes in detail" below.</div>' if len(changed) > VISIBLE_CHANGES else "")
            what = f'<ul class="fa-chg">{rows}</ul>{more}'
        else:
            what = '<div class="fa-summary-note">No differences from the approved design.</div>'
        affected = affected_elements(comparison, proposed, review.approved)
        affect = "".join(f"<dt>{_e(label)} <span class=\"fa-count\">{len(items)}</span></dt>"
                         f"<dd>{_short_list(items, 4) if items else 'none'}</dd>"
                         for label, items in affected.items())
        affect = f'<dl class="fa-affect">{affect}</dl>'
    columns = (f'<div class="fa-compare-col"><div class="fa-label">{icon("compare")}What changes</div>{what}</div>'
               f'<div class="fa-compare-col"><div class="fa-label">{icon("target")}What it affects</div>{affect}</div>'
               f'<div class="fa-compare-col"><div class="fa-label">{icon("review")}Your decision</div>'
               f'{_outcomes(review)}</div>')
    return (f'<div class="fa-compare"><div class="fa-compare-head">{head}</div>'
            f'<div class="fa-compare-body">{columns}</div></div>')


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


# ---------- the six accordions ----------

def _is_member(element: str) -> bool:
    return "." in element


def _is_diagram(element: str) -> bool:
    return element.startswith(("SEQ-", "ACT-FLOW-"))


def trace_summary(comparison: DesignComparison) -> str:
    if not comparison.coverage:
        return "not checked"
    total = len(comparison.coverage)
    return f"{total - len(comparison.untraced_requirements)}/{total} requirements traced"


def traceability_html(comparison: DesignComparison, titles: dict[str, str] | None = None) -> str:
    """Requirement -> use cases, classes, methods and diagrams, one aligned row each; gaps and unknown references
    clearly marked. Methods are a count (their names in its tooltip): 20 to 40 ids per requirement were unreadable."""
    if not comparison.coverage:
        return '<div class="fa-muted">No approved requirements were found, so traceability cannot be checked.</div>'
    titles = titles or {}
    total = len(comparison.coverage)
    traced = total - len(comparison.untraced_requirements)
    chips = [_chip(f"{traced} of {total} requirements traced", "added")]
    if comparison.untraced_requirements:
        chips.append(_chip(f"{len(comparison.untraced_requirements)} without a design element", "removed"))
    if comparison.unknown_requirements:
        chips.append(_chip(f"{len(comparison.unknown_requirements)} unknown reference(s)", "removed"))
    rows = ['<div class="fa-trow fa-thead"><span>Requirement</span><span>Use cases</span><span>Classes</span>'
            '<span>Methods</span><span>Sequence diagrams</span></div>']
    for req, elements in comparison.coverage.items():
        title = f'<span class="fa-cell-sub" title="{_e(titles[req])}">{_e(titles[req])}</span>' if req in titles else ""
        first = f'<span><span class="fa-req-id">{_e(req)}</span>{title}</span>'
        if not elements:
            rows.append(f'<div class="fa-trow">{first}<span style="grid-column: 2 / -1">'
                        '<span class="fa-chip fa-chip-removed">no design element</span></span></div>')
            continue
        use_cases = [e for e in elements if e.startswith("UC-")]
        classes = [e.removeprefix("CLS-") for e in elements if e.startswith("CLS-")]
        members = [e for e in elements if _is_member(e)]
        diagrams = [e for e in elements if _is_diagram(e)]
        methods = (f'<span title="{_e(", ".join(members))}">{len(members)}</span>' if members
                   else '<span class="fa-cell-muted">—</span>')
        rows.append(f'<div class="fa-trow">{first}<span class="fa-idtext">{_short_list(use_cases, 4)}</span>'
                    f'<span>{_short_list(classes, 4)}</span>{methods}'
                    f'<span class="fa-idtext">{_short_list(diagrams, 3)}</span></div>')
    parts = [f'<div class="fa-summary">{"".join(chips)}</div>',
             f'<div class="fa-table fa-trace-grid">{"".join(rows)}</div>']
    if comparison.unknown_requirements:
        unknown = ", ".join(comparison.unknown_requirements)
        parts.append(f'<div class="fa-muted">The design refers to {_e(unknown)}, which '
                     f'{"is" if len(comparison.unknown_requirements) == 1 else "are"} not in the approved requirements.</div>')
    return "".join(parts)


def use_cases_html(model: DesignModel) -> str:
    """Use cases with their actors and the requirements they cover."""
    if not model.use_cases:
        return ""
    actors = {a.id: a.name for a in model.actors}
    rows = ['<div class="fa-trow fa-thead"><span>ID</span><span>Use case</span><span>Actors</span>'
            '<span>Requirements</span></div>']
    for u in model.use_cases:
        description = (f'<span class="fa-cell-sub" title="{_e(u.description)}">{_e(u.description)}</span>'
                       if u.description else "")
        rows.append(f'<div class="fa-trow"><span class="fa-req-id">{_e(u.id)}</span>'
                    f'<span><span class="fa-cell-main">{_e(u.name)}</span>{description}</span>'
                    f'<span>{_short_list([actors.get(a, a) for a in u.actors], 4)}</span>'
                    f'<span class="fa-idtext">{_short_list(u.traces, 5)}</span></div>')
    return f'<div class="fa-table fa-uc-grid">{"".join(rows)}</div>'


def relations_html(model: DesignModel) -> str:
    """Relationships between classes, by kind, then the dependencies between components."""
    if not model.relations and not any(c.depends_on for c in model.components):
        return ""
    parts = []
    if model.relations:
        kinds = Counter(r.kind for r in model.relations)
        parts.append(f'<div class="fa-summary">{"".join(_chip(f"{n} {kind}") for kind, n in kinds.most_common())}</div>')
        names = {c.id: c.name for c in model.classes}
        rows = ['<div class="fa-trow fa-thead"><span>Classes</span><span>Kind</span><span>Label · multiplicity</span></div>']
        for r in model.relations:
            extra = [r.label] if r.label else []
            if r.source_multiplicity or r.target_multiplicity:
                extra.append(f"{r.source_multiplicity or '?'} to {r.target_multiplicity or '?'}")
            ends = f"{names.get(r.source, r.source.removeprefix('CLS-'))} → {names.get(r.target, r.target.removeprefix('CLS-'))}"
            rows.append(f'<div class="fa-trow"><span class="fa-cell-main">{_e(ends)}</span>'
                        f'<span class="fa-kind">{_e(r.kind)}</span>'
                        f'<span class="fa-cell-muted">{_e(" · ".join(extra)) or "—"}</span></div>')
        parts.append(f'<div class="fa-table fa-rel-grid">{"".join(rows)}</div>')
    names = {c.id: c.name for c in model.components}
    deps = [(c.name, names.get(d, d)) for c in model.components for d in c.depends_on]
    if deps:
        rows = "".join(f'<div class="fa-trow"><span class="fa-cell-main">{_e(a)} → {_e(b)}</span>'
                       '<span class="fa-kind">depends on</span><span class="fa-cell-muted">component</span></div>'
                       for a, b in deps)
        parts.append(f'<div class="fa-subhead">Component dependencies <span class="fa-count">{len(deps)}</span></div>'
                     f'<div class="fa-table fa-rel-grid">{rows}</div>')
    return "".join(parts)


def diagrams_html(model: DesignModel) -> str:
    """Behaviour diagrams declared in the model, numbered; each is drawn in the UML diagram viewer."""
    if not model.behavior:
        return ""
    use_cases = {u.id: u.name for u in model.use_cases}
    rows = "".join(
        f'<div class="fa-trow"><span class="fa-index">{index}</span><span class="fa-idtext">{_e(b.id)}</span>'
        f'<span>{_e(b.kind)} diagram for {_e(b.use_case)}'
        + (f' <span class="fa-cell-muted">· {_e(use_cases[b.use_case])}</span>' if b.use_case in use_cases else "")
        + f'</span><span class="fa-idtext fa-cell-muted">{_e(b.file)}</span></div>'
        for index, b in enumerate(model.behavior, start=1))
    note = '<div class="fa-muted">Each one is drawn in the UML Diagram Viewer, with its PlantUML source.</div>'
    return f'<div class="fa-table fa-beh-grid">{rows}</div>{note}'


def class_card(design_class: DesignClass, kind: str | None = None, collapsible: bool = True) -> str:
    """A class row: name and ID, its one-line responsibility and type badges; opened, its attributes, methods,
    implemented requirements and module."""
    tags = _tag(design_class.layer) + (_tag(design_class.kind) if design_class.kind != "class" else "")
    responsibility = design_class.rationale or "No responsibility statement given."
    head = (f'<div class="fa-req-head fa-cls-head"><span class="fa-cls-name">'
            f'<span class="fa-req-title">{_e(design_class.name)}</span>'
            f'<span class="fa-cls-id">{_e(design_class.id)}</span></span>'
            f'<span class="fa-cls-desc">{_e(responsibility)}</span>'
            f'<span class="fa-req-pills">{tags}{_pill(kind) if kind else ""}</span></div>')
    parts = [f'<div class="fa-req-statement">{_e(design_class.rationale)}</div>'] if design_class.rationale else []
    members = []
    if design_class.attributes:
        items = "".join(f"<li>{_e(a.name)}: {_e(a.type)}</li>" for a in design_class.attributes)
        members.append(f'<div><div class="fa-label">Attributes</div><ul class="fa-list">{items}</ul></div>')
    if design_class.methods:
        items = "".join(
            f"<li>{_e(m.signature())}"
            + (f' <span class="fa-muted">({_e(", ".join(m.traces))})</span>' if m.traces else "") + "</li>"
            for m in design_class.methods)
        members.append(f'<div><div class="fa-label">Methods</div><ul class="fa-list">{items}</ul></div>')
    if design_class.values:
        members.append(f'<div><div class="fa-label">Values</div><div class="fa-muted">'
                       f'{_e(", ".join(design_class.values))}</div></div>')
    if members:
        parts.append(f'<div class="fa-cls-members">{"".join(members)}</div>')
    implements = ", ".join(design_class.traces) or "no requirements"
    parts.append(f'<div class="fa-muted">Implements: {_e(implements)} · Module: {_e(design_class.module_path)}</div>')
    css = f"fa-req fa-req-{kind or 'neutral'}"
    label = _e(f"{design_class.id} {design_class.name}")
    if collapsible:
        return f'<details class="{css}" title="{label}"><summary>{head}</summary>{"".join(parts)}</details>'
    return f'<div class="{css}" title="{label}">{head}{"".join(parts)}</div>'


def _class_group(design_class: DesignClass) -> str:
    return "interface" if design_class.kind == "interface" else design_class.layer


def classes_html(model: DesignModel, kinds: dict[str, str] | None = None) -> str:
    """Classes grouped UI / Service / Domain / Repository / Interface, then components and deployment nodes."""
    kinds = kinds or {}
    parts = []
    for group, title in CLASS_GROUPS:
        members = [c for c in model.classes if _class_group(c) == group]
        if members:
            parts.append(f'<div class="fa-subhead">{_e(title)} <span class="fa-count">{len(members)}</span></div>'
                         f'<div class="fa-cls-list">{"".join(class_card(c, kinds.get(c.id)) for c in members)}</div>')
    names = {c.id: c.name for c in model.components}
    if model.components:
        rows = "".join(
            f'<div class="fa-trow"><span><span class="fa-cell-main">{_e(c.name)}</span>'
            f'<span class="fa-cls-id">{_e(c.id)}</span></span>'
            f'<span>{_e(c.description) if c.description else "<span class=fa-cell-muted>No description</span>"}</span>'
            f'<span class="fa-cell-muted">{_e("depends on " + _join([names.get(d, d) for d in c.depends_on])) if c.depends_on else "no dependencies"}</span></div>'
            for c in model.components)
        parts.append(f'<div class="fa-subhead">Components <span class="fa-count">{len(model.components)}</span></div>'
                     f'<div class="fa-table fa-cmp-grid">{rows}</div>')
    if model.deployment:
        rows = "".join(
            f'<div class="fa-trow"><span><span class="fa-cell-main">{_e(n.name)}</span>'
            f'<span class="fa-cls-id">{_e(n.id)}</span></span>'
            f'<span>{_e("runs " + _join([names.get(r, r) for r in n.runs])) if n.runs else "runs nothing"}</span>'
            '<span class="fa-cell-muted">deployment node</span></div>'
            for n in model.deployment)
        parts.append(f'<div class="fa-subhead">Deployment nodes <span class="fa-count">{len(model.deployment)}</span>'
                     f'</div><div class="fa-table fa-cmp-grid">{rows}</div>')
    return f'<div class="fa-cls-wrap">{"".join(parts)}</div>' if parts else ""


def architecture_html(model: DesignModel, kinds: dict[str, str] | None = None) -> str:
    """Overview, use cases, relations, behaviour diagrams and the classes, as one block (no accordions)."""
    return (overview_html(model) + use_cases_html(model) + relations_html(model) + diagrams_html(model)
            + classes_html(model, kinds))


# ---------- the element panel ----------

def _class_type(design_class: DesignClass) -> str:
    if design_class.kind == "interface":
        return "Interface"
    if design_class.kind == "enum":
        return "Enumeration"
    return CLASS_TYPES.get(design_class.layer, design_class.layer)


def element_labels(model: DesignModel) -> dict[str, tuple[str, str, str]]:
    """Element ID -> (name, type, secondary id) for the selector and the element card: "ExpenseService — Service",
    "User — Actor". Same IDs and order as design_explain.element_options()."""
    from finagent.orchestrator.design_explain import element_options, relation_id

    classes = {c.id: c for c in model.classes}
    use_cases = {u.id: u.name for u in model.use_cases}
    found: dict[str, tuple[str, str, str]] = {}
    for a in model.actors:
        found[a.id] = (a.name, "System actor" if a.kind == "system" else "Actor", a.id)
    for u in model.use_cases:
        found[u.id] = (u.name, "Use case", u.id)
    for c in model.classes:
        found[c.id] = (c.name, _class_type(c), c.id)
    for r in model.relations:
        ends = [classes[i].name if i in classes else i for i in (r.source, r.target)]
        found[relation_id(r)] = (f"{ends[0]} → {ends[1]}", f"Relation ({r.label or r.kind})", relation_id(r))
    for c in model.components:
        found[c.id] = (c.name, "Component", c.id)
    for n in model.deployment:
        found[n.id] = (n.name, "Deployment node", n.id)
    for b in model.behavior:
        found[b.id] = (use_cases.get(b.use_case, b.use_case), f"{b.kind.capitalize()} diagram", b.id)
    return {key: found[key] for key in element_options(model) if key in found}


def element_label(entry: tuple[str, str, str]) -> str:
    name, kind, element_id = entry
    bare = element_id.split("-", 1)[-1].lower()
    repeats = bare == name.replace(" ", "").lower() or element_id == name        # CLS-Expense, ACT-User: no news
    secondary = "" if repeats or kind.startswith("Relation") else f" · {element_id}"
    return f"{name} — {kind}{secondary}"


def _fact_value(value: str) -> str:
    items = [item.strip().rstrip(".") for item in value.split("; ") if item.strip()]
    if len(items) > 1:
        rows = [f"<li>{_e(item)}</li>" for item in items]
        if len(rows) <= VISIBLE_FACTS + 1:
            return "<ul>" + "".join(rows) + "</ul>"
        return ("<ul>" + "".join(rows[:VISIBLE_FACTS]) + "</ul>"
                f'<details class="fa-more fa-more-flush"><summary>Show {len(rows) - VISIBLE_FACTS} more</summary>'
                "<ul>" + "".join(rows[VISIBLE_FACTS:]) + "</ul></details>")
    if value.rstrip(".").lower() in ("none", "nothing", "no use case", "no deployment node", "none saved"):
        return f'<span class="fa-cell-muted">{_e(value.rstrip("."))}</span>'
    return _e(value)


def explanation_rows(text: str) -> tuple[str, list[tuple[str, str]]]:
    """explain_design()'s answer as (source line, [(label, value HTML)]): its "Key: value" lines under the card's
    labels (Purpose, Responsibilities, Related requirements, ...). A line of another shape is kept as "Details"."""
    blocks = [b.strip() for b in text.split("\n\n") if b.strip()]
    source = blocks.pop(0).rstrip(":") if blocks and blocks[0].startswith("From the ") and blocks[0].endswith(":") else ""
    rows: list[tuple[str, str]] = []
    for line in blocks:
        if line.startswith("**") and line.endswith("**"):
            continue                                            # the title: the card header names the element
        if line.startswith(RATIONALE_PREFIX):
            label, value = "Design rationale", _e(line[len(RATIONALE_PREFIX):])
        elif line.startswith("No alternative was recorded"):
            label, value = "Design rationale", f'<span class="fa-cell-muted">{_e(line)}</span>'
        elif ": " in line and (line.split(": ", 1)[0] in FACT_LABELS or len(line.split(": ", 1)[0]) <= 40):
            key, rest = line.split(": ", 1)
            label, value = FACT_LABELS.get(key, key), _fact_value(rest)
        else:
            label, value = "Details", _e(line)
        if rows and rows[-1][0] == label:                         # e.g. two "Behaviour diagram:" lines
            rows[-1] = (label, rows[-1][1] + "<br>" + value)
        else:
            rows.append((label, value))
    return source, rows


def element_card_html(entry: tuple[str, str, str], text: str) -> str:
    name, kind, element_id = entry
    source, rows = explanation_rows(text)
    facts = "".join(f"<dt>{_e(label)}</dt><dd>{value}</dd>" for label, value in rows)
    return (f'<div class="fa-el-wrap"><div class="fa-el-head"><span class="fa-el-name">{_e(name)}</span>'
            f'<span class="fa-el-type">{_e(kind)}</span><span class="fa-el-id">{_e(element_id)}</span>'
            + (f'<span class="fa-el-source">{_e(source)}</span>' if source else "")
            + f'</div><dl class="fa-el-facts">{facts}</dl></div>')


def step_head_html(index: int) -> str:
    """One step of the element workflow: a numbered green circle, its title and a short subtitle."""
    title, text = ELEMENT_STEPS[index - 1]
    return (f'<div class="fa-estep"><span class="fa-estep-num">{index}</span><div><div class="fa-estep-title">'
            f'{_e(title)}</div><div class="fa-estep-text">{_e(text)}.</div></div></div>')


STEP_ARROW = '<div class="fa-estep-arrow" aria-hidden="true">→</div>'


def element_summary_html(entry: tuple[str, str, str], text: str) -> str:
    """The compact summary of step 2: name, type, ID and the element's purpose (from the saved design)."""
    name, kind, element_id = entry
    _, rows = explanation_rows(text)
    purpose = next((value for label, value in rows if label in ("Purpose", "Details")), "")
    return (f'<div class="fa-esum"><div class="fa-el-head"><span class="fa-esum-name">{_e(name)}</span>'
            f'<span class="fa-el-type">{_e(kind)}</span><span class="fa-el-id">{_e(element_id)}</span></div>'
            + (f'<div class="fa-esum-text">{purpose}</div>' if purpose else "") + "</div>")


def _element_data(model: DesignModel, element_id: str) -> dict[str, Any]:
    from finagent.orchestrator.design_explain import relation_id

    for group in (model.actors, model.use_cases, model.classes, model.components, model.deployment, model.behavior):
        for element in group:
            if element.id == element_id:
                return element.model_dump(by_alias=True, exclude_none=True)
    for relation in model.relations:
        if relation_id(relation) == element_id:
            return relation.model_dump(by_alias=True, exclude_none=True)
    return {}


# ---------- render (Streamlit) ----------

def render_design(workspace: Workspace, staged_files: list[str], phase_code: str = "P2") -> tuple | None:
    """The P2/P3 Artifact view: proposal review when one is staged, otherwise the approved design. Read-only; returns
    the developer's choice in the element panel ("explain", id) or ("change", id, text), which the page performs."""
    import streamlit as st

    review = load_design_review(workspace)
    titles = requirement_titles(workspace)
    with st.container(key="design_view"):
        if review.status == "ok" and review.comparison is not None and review.proposed is not None:
            _render_proposal(st, review, phase_code)
            model, comparison = review.proposed, review.comparison
        else:
            if review.status == "invalid":
                st.error(f"{review.error} The technical details below show the raw proposal.")
            _render_approved(st, workspace, review)
            model = review.approved
            comparison = (compare_designs(None, model, requirement_ids=list(titles) if titles else None)
                          if model is not None else None)
        # The key action first: one green card to review or change an element, then the technical sections.
        action = element_panel(st, workspace, review)
        if model is not None and comparison is not None:
            _render_explore(st, workspace, review, model, comparison, titles)
        _render_technical(st, workspace, staged_files, review)
    return action


def _render_proposal(st, review: DesignReview, phase_code: str) -> None:
    comparison, model = review.comparison, review.proposed
    st.markdown(design_header(review) + compare_card_html(review, phase_code), unsafe_allow_html=True)
    warning = downstream_warning(review.downstream_stale)
    if warning:
        st.warning(warning, icon=":material/warning:")
    if not comparison.is_initial:
        changed = [c for c in comparison.changes if c.kind != "unchanged"]
        if changed:
            with st.expander(f"All changes in detail ({len(changed)})", icon=":material/difference:"):
                html_parts = [change_summary_html(comparison)]
                for kind in ("modified", "added", "removed"):
                    items = comparison.by_kind(kind)
                    if items:
                        html_parts.append(section_title(KIND_TITLES[kind], len(items))
                                          + "".join(change_card(c, comparison.approved_version) for c in items))
                html_parts.append(implications_html(comparison.implications))
                st.markdown("".join(html_parts), unsafe_allow_html=True)
        unchanged = comparison.by_kind("unchanged")
        if unchanged:
            with st.expander(f"Unchanged elements ({len(unchanged)})", icon=":material/check_circle:"):
                items = "".join(f"<li>{_e(GROUP_SINGULAR[c.group])}: {_e(c.label)}</li>" for c in unchanged)
                st.markdown(f'<ul class="fa-list">{items}</ul>', unsafe_allow_html=True)
    before = None if comparison.is_initial else review.approved
    subtitle = f"The Designer's reasoning for proposed v{comparison.proposed_version}"
    st.markdown(overview_html(model, before) + rationale_card(review.rationale, model, subtitle),
                unsafe_allow_html=True)


def _render_approved(st, workspace: Workspace, review: DesignReview) -> None:
    if review.approved is None:
        if review.status != "invalid":
            rejected = rejected_version(workspace, "design")
            st.caption(NO_APPROVED_DESIGN.format(version=rejected) if rejected else NO_DESIGN)
        return
    model = review.approved
    version = review.approved_version if review.approved_version is not None else model.version
    st.markdown(design_header(review) + overview_html(model)
                + rationale_card(review.approved_rationale, model, f"Why the Designer chose this structure (v{version})"),
                unsafe_allow_html=True)


def _render_explore(st, workspace: Workspace, review: DesignReview, model: DesignModel,
                    comparison: DesignComparison, titles: dict[str, str]) -> None:
    """Six accordions of the same height, all closed at first: details on demand."""
    kinds = {} if comparison.is_initial else {
        c.key: c.kind for c in comparison.by_group("class") if c.kind in ("added", "modified")}
    st.markdown(block_title("cube", "Explore the design", "Open a section for its details"), unsafe_allow_html=True)
    behaviour = len(model.behavior)
    with st.container(key="design_explore"):     # two columns: a row opens to full width while one is open
        with st.container(key="design_explore_row1"):
            with st.expander(f"Requirements traceability `{trace_summary(comparison)}`", icon=":material/fact_check:"):
                st.markdown(traceability_html(comparison, titles), unsafe_allow_html=True)
            with st.expander(f"Relations & dependencies `{_count(len(model.relations), 'relation', 'relations')}`",
                             icon=":material/hub:"):
                st.markdown(relations_html(model) or '<div class="fa-muted">No relations in this design.</div>',
                            unsafe_allow_html=True)
        with st.container(key="design_explore_row2"):
            with st.expander(f"Use cases `{_count(len(model.use_cases), 'use case', 'use cases')}`",
                             icon=":material/ads_click:"):
                st.markdown(use_cases_html(model) or '<div class="fa-muted">No use cases in this design.</div>',
                            unsafe_allow_html=True)
            with st.expander(f"Behaviour diagrams `{_count(behaviour, 'diagram', 'diagrams')}`",
                             icon=":material/schema:"):
                st.markdown(diagrams_html(model) or '<div class="fa-muted">No behaviour diagrams in this design.</div>',
                            unsafe_allow_html=True)
        with st.container(key="design_explore_row3"):
            with st.expander(f"Classes & components `{_count(len(model.classes), 'class', 'classes')} · "
                             f"{_count(len(model.components), 'component', 'components')}`",
                             icon=":material/deployed_code:"):
                st.markdown(classes_html(model, kinds) or '<div class="fa-muted">No classes in this design.</div>',
                            unsafe_allow_html=True)
            _render_diagrams(st, workspace, review)


def _toggle(st, key: str) -> None:
    st.session_state[key] = not st.session_state.get(key, False)


def element_panel(st, workspace: Workspace, review: DesignReview) -> tuple | None:
    """P2/P3: one accordion, closed at first. Inside, three steps side by side: select one element of the design on
    screen, see why it exists (from the saved design, no model call; full details and Explain on demand), then
    request a change (a new Designer proposal you review). Opening or closing it never reruns the page, and every
    control keeps its value while it is closed: the widgets stay rendered inside it."""
    from finagent.orchestrator.design_explain import element_options, explain_design

    model = review.proposed or review.approved
    options = element_options(model) if model is not None else {}
    if not options:
        return None
    labels = element_labels(model)
    which = "proposed" if review.proposed is not None else "approved"
    slug = workspace.root.name
    key = f"design_element_{slug}"
    if st.session_state.get(key) not in options:      # an element of an earlier design: start again
        st.session_state.pop(key, None)
    details_key = f"design_element_details_{slug}"
    action = None
    with st.container(key="design_element_review"):
        with st.expander(f"{ELEMENT_TITLE} *{ELEMENT_SUBTITLE}*", icon=":material/edit:",
                         key=f"design_element_open_{slug}"):
            one, arrow1, two, arrow2, three = st.columns([1, 0.07, 1, 0.07, 1.15], gap="small")
            with one:
                st.markdown(step_head_html(1), unsafe_allow_html=True)
                chosen = st.selectbox(f"Element of the {which} design", list(options),
                                      format_func=lambda i: element_label(labels[i]) if i in labels else options[i],
                                      key=key, label_visibility="collapsed",
                                      help="Actors, use cases, classes, relations, components, nodes and behaviour "
                                           "diagrams.")
            explanation = explain_design(workspace, "", element_id=chosen)
            entry = labels.get(chosen, (options[chosen], "", chosen))
            arrow1.markdown(STEP_ARROW, unsafe_allow_html=True)
            with two:
                st.markdown(step_head_html(2) + element_summary_html(entry, explanation), unsafe_allow_html=True)
                shown = st.session_state.get(details_key, False)
                st.button("Hide element details" if shown else "Show element details", key="design_element_details",
                          icon=":material/expand_less:" if shown else ":material/info:",
                          on_click=_toggle, args=(st, details_key),
                          help="The element's purpose, relationships, diagrams and design rationale, from the saved "
                               "design. No AI request.")
            arrow2.markdown(STEP_ARROW, unsafe_allow_html=True)
            with three:
                st.markdown(step_head_html(3), unsafe_allow_html=True)
                request = st.text_area("Request a change to this element", key=f"comment_design_element_{chosen}",
                                       height=88, label_visibility="collapsed",
                                       placeholder="For example: split this class, rename it, or add the missing "
                                                   "method.")
                if st.button("Request change", key="design_element_change", icon=":material/send:",
                             disabled=not request.strip(), help=CHANGE_HELP):
                    action = ("change", chosen, request)
                if not request.strip():
                    st.markdown(f'<span class="fa-disabled-reason">{icon("info")}{_e(CHANGE_DISABLED)}</span>',
                                unsafe_allow_html=True)
                else:
                    st.markdown(f'<span class="fa-disabled-reason">{icon("info")}One AI request: a new design '
                                'proposal you review.</span>', unsafe_allow_html=True)
            if st.session_state.get(details_key, False):
                with st.container(border=True, key="design_element_card"):
                    st.markdown(element_card_html(entry, explanation), unsafe_allow_html=True)
                    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                        if st.button("Explain this design decision", key="design_element_why", icon=":material/help:",
                                     help="Keeps the question and this explanation in the design chat. No AI "
                                          "request."):
                            action = ("explain", chosen)
                        st.caption("Saved in the Chat tab · no AI request", width="content")
                    with st.expander("Advanced technical details", icon=":material/code:"):
                        st.caption("Element ID, and the label sent to the Designer with a change request")
                        st.code(f"{chosen}\n{options[chosen]}", language="text")
                        change = next((c for c in (review.comparison.changes if review.comparison else [])
                                       if c.key == chosen.removeprefix("REL:") and c.kind != "unchanged"), None)
                        if change is not None:
                            st.caption(f"Difference from the approved design: {change.kind}")
                            st.code("\n".join(change.details) or change.kind, language="text")
                        st.caption(f"Definition in the {which} design/model.json")
                        st.json(_element_data(model, chosen), expanded=False)
    return action


def diagram_sources(workspace: Workspace, review: DesignReview,
                    side: Literal["on_screen", "approved"] = "on_screen") -> dict[str, str]:
    """Title -> PlantUML for the design on screen (the proposal under review, else the approved design), or for the
    approved design (side="approved", to compare with a proposal): the diagrams computed from that model.json, then
    each sequence or activity diagram file of the same side."""
    from finagent.orchestrator.uml_render import model_diagrams

    proposed = review.proposed if side == "on_screen" else None
    model = proposed or review.approved
    if model is None:
        return {}
    base = workspace.staging_dir if proposed is not None else workspace.root
    sources = model_diagrams(model)
    for diagram in model.behavior:
        path = base / diagram.file
        if path.is_file():
            sources[f"{diagram.id} ({diagram.kind}, {diagram.use_case})"] = path.read_text(encoding="utf-8")
    return sources


def svg_block(svg: str, full_size: bool = False) -> str:
    """The rendered diagram as an image (an <img> never runs anything inside the SVG): fitted to the page width, or
    at full size in a scrollable frame."""
    import base64

    data = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    size = "max-width:none" if full_size else "max-width:100%;height:auto"
    return ('<div class="fa-uml" style="overflow:auto;max-height:820px;border:1px solid rgba(128,128,128,.25);'
            'border-radius:8px;padding:12px;background:#fff">'
            f'<img alt="UML diagram" src="data:image/svg+xml;base64,{data}" style="{size}"></div>')


def plantuml_source_html(source: str) -> str:
    """The PlantUML text, collapsed (an expander cannot sit inside the viewer's expander)."""
    return (f'<details class="fa-more fa-more-flush"><summary>Technical source (PlantUML)</summary>'
            f'<pre>{_e(source)}</pre></details>')


def _render_diagrams(st, workspace: Workspace, review: DesignReview) -> None:
    from finagent.orchestrator.uml_render import render_svg

    sources = diagram_sources(workspace, review)
    if not sources:
        return
    which = "proposed" if review.proposed is not None else "approved"
    with st.expander(f"UML Diagram Viewer `{_count(len(sources), 'diagram', 'diagrams')}`",
                     icon=":material/account_tree:"):
        approved = diagram_sources(workspace, review, side="approved") if review.proposed is not None else {}
        pick, switches = st.columns([3, 2], vertical_alignment="bottom")
        title = pick.selectbox(f"Diagram of the {which} design", list(sources), key=f"uml_{workspace.root.name}",
                               help="Use case, class and architecture diagrams are drawn from design/model.json; "
                                    "sequence and activity diagrams from their PlantUML files. Rendered on this "
                                    "computer with PlantUML; the design is never sent anywhere.")
        with switches.container(horizontal=True, vertical_alignment="center", gap="medium"):
            compare = bool(approved) and st.toggle(
                "Compare with the approved design", key=f"uml_compare_{workspace.root.name}",
                help="The same diagram of the approved design next to the proposal's.")
            full = (not compare) and st.toggle(
                "Full size", key=f"uml_full_{workspace.root.name}",
                help="Off: the whole diagram fits the page. On: actual size, scroll to read the details.")
        if compare:
            _compare_diagrams(st, review, title, approved.get(title), sources[title])
            st.markdown(plantuml_source_html(sources[title]), unsafe_allow_html=True)
            return
        with st.spinner("Rendering the diagram..."):
            svg, problem = render_svg(sources[title])
        if problem:
            st.warning(f"{problem}.", icon=":material/info:")
        if svg:
            st.markdown(svg_block(svg, full_size=full), unsafe_allow_html=True)
            st.download_button("Download SVG", svg, file_name=f"{title.split(' ')[0].lower()}.svg",
                               mime="image/svg+xml", key=f"uml_download_{workspace.root.name}",
                               icon=":material/download:")
        st.markdown(plantuml_source_html(sources[title]), unsafe_allow_html=True)


def _compare_diagrams(st, review: DesignReview, title: str, approved: str | None, proposed: str) -> None:
    """Approved and proposed versions of one diagram, side by side; a diagram only one side has says so."""
    from finagent.orchestrator.uml_render import render_svg

    columns = st.columns(2)
    for column, label, source in ((columns[0], f"Approved v{review.approved_version}", approved),
                                  (columns[1], f"Proposed v{review.proposed_version}", proposed)):
        with column:
            st.caption(label)
            if source is None:
                st.info("This diagram is new in the proposal.", icon=":material/fiber_new:")
                continue
            with st.spinner("Rendering the diagram..."):
                svg, problem = render_svg(source)
            if problem:
                st.warning(f"{problem}.", icon=":material/info:")
                st.code(source, language="text")
            if svg:
                st.markdown(svg_block(svg), unsafe_allow_html=True)


def _render_technical(st, workspace: Workspace, staged_files: list[str], review: DesignReview) -> None:
    proposed_path = workspace.staging_dir / DESIGN_MODEL
    approved_path = workspace.root / DESIGN_MODEL
    if not staged_files and not approved_path.exists():
        return
    raw_path = proposed_path if proposed_path.exists() else approved_path
    with st.expander(TECHNICAL_TITLE, icon=":material/code:"):
        if staged_files:
            st.caption("Staged files: " + ", ".join(staged_files))
            st.code(workspace.diff_staged(staged_files) or "(no changes)", language="diff")
        if raw_path.exists():
            st.caption(("Proposed" if raw_path == proposed_path else "Approved") + " design/model.json")
            raw = raw_path.read_text(encoding="utf-8")
            try:
                st.json(json.loads(raw), expanded=False)
            except json.JSONDecodeError:
                st.code(raw, language="json")
        model = review.proposed or review.approved
        base = workspace.staging_dir if review.proposed is not None else workspace.root
        for diagram in (model.behavior if model else []):
            path = base / diagram.file
            if path.exists():
                st.caption(f"{diagram.id} · {diagram.file}")
                st.code(path.read_text(encoding="utf-8"), language="text")
