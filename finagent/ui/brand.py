"""FinAgent Studio brand identity (WP4 Step B2-A).

The emblem is a small agent network that forms an F: five nodes (agents) joined by
handoffs. The stem and the two arms are the main workflow path; the light accent
node stands for the value the software delivers; the soft diagonal link closes a
feedback loop between agents. One geometry feeds both renderers:
  logo_svg()  vector, for the sidebar, documentation and slides
  logo_png()  raster drawn with Pillow, for the browser favicon and app icons
Export everything with:   python -m finagent.ui.brand docs/brand
"""
from __future__ import annotations

import sys
from pathlib import Path

BRAND_GREEN = "#004225"       # British Racing Green
BRAND_GREEN_HOVER = "#005C38"
BRAND_SURFACE = "#EAF3EE"
VIEWBOX = 64
TILE_RADIUS = 14

# Geometry on a 64 x 64 grid: (start, end, kind) and (centre, radius, kind)
LINKS: list[tuple[tuple[float, float], tuple[float, float], str]] = [
    ((44, 16), (38, 32), "soft"),   # feedback loop between agents
    ((22, 16), (22, 48), "main"),   # stem
    ((22, 16), (44, 16), "main"),   # top arm
    ((22, 32), (38, 32), "main"),   # middle arm
]
NODES: list[tuple[tuple[float, float], float, str]] = [
    ((22, 16), 5.0, "main"),
    ((44, 16), 5.0, "main"),
    ((22, 48), 5.0, "main"),
    ((38, 32), 4.5, "accent"),
    ((22, 32), 3.0, "main"),        # junction on the stem
]
STROKE = {"main": 4.5, "soft": 2.5}

# Colours per variant. "soft" is pre-blended (no transparency) so SVG and PNG match exactly.
PALETTES: dict[str, dict[str, str | None]] = {
    "tile": {"tile": BRAND_GREEN, "main": "#FFFFFF", "accent": "#9FE0BE", "soft": "#739787"},
    "inverse": {"tile": "#FFFFFF", "main": BRAND_GREEN, "accent": "#2E8B57", "soft": "#99B3A8"},
    "mark": {"tile": None, "main": BRAND_GREEN, "accent": "#2E8B57", "soft": "#99B3A8"},
}


def logo_svg(size: int = 32, variant: str = "tile", title: str = "FinAgent Studio") -> str:
    """The emblem as an inline SVG string."""
    palette = PALETTES[variant]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
             f'viewBox="0 0 {VIEWBOX} {VIEWBOX}" role="img" aria-label="{title}"><title>{title}</title>']
    if palette["tile"]:
        parts.append(f'<rect width="{VIEWBOX}" height="{VIEWBOX}" rx="{TILE_RADIUS}" fill="{palette["tile"]}"/>')
    for (x1, y1), (x2, y2), kind in LINKS:
        parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{palette[kind]}" '
                     f'stroke-width="{STROKE[kind]}" stroke-linecap="round"/>')
    for (cx, cy), radius, kind in NODES:
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="{palette[kind]}"/>')
    parts.append("</svg>")
    return "".join(parts)


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    value = hex_colour.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def logo_png(size: int = 64, variant: str = "tile"):
    """The emblem as a Pillow image (RGBA), drawn at 4x and downsampled for smooth edges."""
    from PIL import Image, ImageDraw

    palette = PALETTES[variant]
    scale = 4
    canvas = size * scale
    k = canvas / VIEWBOX
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    if palette["tile"]:
        draw.rounded_rectangle([0, 0, canvas - 1, canvas - 1], radius=int(TILE_RADIUS * k),
                               fill=_rgb(palette["tile"]))
    for (x1, y1), (x2, y2), kind in LINKS:
        width = max(1, int(STROKE[kind] * k))
        colour = _rgb(palette[kind])
        draw.line([(x1 * k, y1 * k), (x2 * k, y2 * k)], fill=colour, width=width)
        for x, y in ((x1, y1), (x2, y2)):  # round caps
            r = width / 2
            draw.ellipse([x * k - r, y * k - r, x * k + r, y * k + r], fill=colour)
    for (cx, cy), radius, kind in NODES:
        draw.ellipse([(cx - radius) * k, (cy - radius) * k, (cx + radius) * k, (cy + radius) * k],
                     fill=_rgb(palette[kind]))
    return image.resize((size, size), Image.LANCZOS)


def write_assets(folder: Path | str) -> list[Path]:
    """Export the brand files for documentation, GitHub and presentations."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, variant in (("finagent-logo.svg", "tile"), ("finagent-logo-inverse.svg", "inverse"),
                          ("finagent-mark.svg", "mark")):
        path = folder / name
        path.write_text(logo_svg(256, variant) + "\n", encoding="utf-8")
        written.append(path)
    for size in (64, 512):
        path = folder / f"finagent-icon-{size}.png"
        logo_png(size).save(path)
        written.append(path)
    return written


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "docs/brand"
    for written_path in write_assets(target):
        print(written_path)
        