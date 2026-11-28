"""Draw the background art for the Banknote theme in static/themes.css.

    python tools/theme_art.py

Writes static/themes/guilloche.svg, the banknote rosettes. White strokes; the theme tints them
through a CSS mask. Needs only the standard library.
"""

import math
from pathlib import Path


OUT = Path(__file__).resolve().parents[1] / "static" / "themes"


def rosette(cx, cy, R, r, d, turns=1, steps=900):
    """A hypotrochoid: the curve an engraving lathe draws on a banknote."""
    pts = []
    for k in range(steps + 1):
        t = 2 * math.pi * turns * k / steps
        x = (R - r) * math.cos(t) + d * math.cos((R - r) / r * t)
        y = (R - r) * math.sin(t) - d * math.sin((R - r) / r * t)
        pts.append(f"{cx + x:.1f},{cy + y:.1f}")
    return " ".join(pts)


def wave_band(y0, amp, period, phase, w, n=6, gap=7):
    lines = []
    for j in range(n):
        pts = []
        for x in range(0, w + 1, 8):
            y = y0 + j * gap + amp * math.sin(2 * math.pi * x / period + phase + j * 0.35)
            pts.append(f"{x},{y:.1f}")
        lines.append(f'<polyline points="{" ".join(pts)}"/>')
    return "".join(lines)


def guilloche_svg(w=1600, h=1000):
    parts = []
    for i in range(7):
        R = 300 - i * 14
        parts.append(f'<polyline points="{rosette(1220, 300, R, R / 11, 120 - i * 6)}"/>')
    for i in range(5):
        R = 190 - i * 12
        parts.append(f'<polyline points="{rosette(260, 780, R, R / 13, 70 - i * 5)}"/>')
    parts.append(wave_band(560, 18, 260, 0.0, w, n=8, gap=6))
    parts.append(wave_band(600, 18, 260, math.pi, w, n=8, gap=6))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMid slice">'
            f'<g fill="none" stroke="#fff" stroke-width=".7">{"".join(parts)}</g></svg>')


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    svg = guilloche_svg()
    (OUT / "guilloche.svg").write_text(svg, encoding="utf-8")
    print("guilloche.svg", f"{len(svg) / 1024:.0f} KB")
