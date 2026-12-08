"""The Ork logo, rasterised from the same geometry as the web UI's SVG into coloured half blocks.

SVG (viewBox 512): ring r=172 stroke 40 #5b8cff; glow rings r=150 #7fc4ff (low opacity);
inner ring r=150 stroke 4 #c8ecff; bar x=200 y=170..342 #8a92a3; chevron 312,178 232,256
312,334 #e6e8ee (stroke 32, round caps).
"""

from __future__ import annotations

import math
from functools import lru_cache

from rich.style import Style
from rich.text import Text

BG = (15, 17, 21)          # --bg of the web UI
ACCENT = "#5b8cff"
ACCENT_2 = "#7aa2ff"
MUTED = "#8a92a3"
TEXT = "#e6e8ee"
OK = "#58d68d"
DANGER = "#ef5b6b"
WARN = "#f0b44c"


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


# (shape, colour, opacity) painted in SVG order
def _layers():
    ring = lambda r, w: (lambda x, y: abs(math.hypot(x - 256, y - 256) - r) <= w / 2)
    seg = lambda a, b, w: (lambda x, y: _seg_dist(x, y, *a, *b) <= w / 2)
    return [
        (ring(172, 40), _hex("#5b8cff"), 1.0),
        (ring(150, 26), _hex("#7fc4ff"), 0.06),
        (ring(150, 18), _hex("#7fc4ff"), 0.10),
        (ring(150, 12), _hex("#7fc4ff"), 0.16),
        (ring(150, 8), _hex("#7fc4ff"), 0.28),
        (ring(150, 4), _hex("#c8ecff"), 1.0),
        (seg((200, 170), (200, 342), 32), _hex("#8a92a3"), 1.0),
        (seg((312, 178), (232, 256), 32), _hex("#e6e8ee"), 1.0),
        (seg((232, 256), (312, 334), 32), _hex("#e6e8ee"), 1.0),
    ]


@lru_cache(maxsize=8)
def _raster(size: int, ss: int = 4, view: tuple[int, int] = (56, 456)):
    """size x size pixels (None = background) with ss x ss supersampling."""
    lo, hi = view
    layers = _layers()
    out = []
    for py in range(size):
        row = []
        for px in range(size):
            acc = [0.0, 0.0, 0.0]
            cover = 0.0
            for sy in range(ss):
                for sx in range(ss):
                    x = lo + (px + (sx + 0.5) / ss) * (hi - lo) / size
                    y = lo + (py + (sy + 0.5) / ss) * (hi - lo) / size
                    col, a = list(BG), 0.0
                    for test, c, op in layers:
                        if test(x, y):
                            col = [col[i] * (1 - op) + c[i] * op for i in range(3)]
                            a = a + op * (1 - a)
                    for i in range(3):
                        acc[i] += col[i]
                    cover += a
            n = ss * ss
            row.append(None if cover / n < 0.12 else tuple(int(v / n) for v in acc))
        out.append(row)
    return out


def logo_mark(size: int = 22) -> Text:
    """The round mark: `size` columns, size/2 rows (two pixels per cell with ▀/▄)."""
    px = _raster(size)
    t = Text()
    for y in range(0, size, 2):
        for x in range(size):
            top, bot = px[y][x], px[y + 1][x] if y + 1 < size else None
            if top is None and bot is None:
                t.append(" ")
            elif top is not None and bot is not None:
                t.append("▀", Style(color=f"rgb{top}", bgcolor=f"rgb{bot}"))
            elif top is not None:
                t.append("▀", Style(color=f"rgb{top}"))
            else:
                t.append("▄", Style(color=f"rgb{bot}"))
        t.append("\n")
    t.rstrip()
    return t


WORDMARK = [
    " ██████╗ ██████╗ ██╗  ██╗",
    "██╔═══██╗██╔══██╗██║ ██╔╝",
    "██║   ██║██████╔╝█████╔╝ ",
    "██║   ██║██╔══██╗██╔═██╗ ",
    "╚██████╔╝██║  ██║██║  ██╗",
    " ╚═════╝ ╚═╝  ╚═╝╚═╝  ╚═╝",
]


def _lerp(a: str, b: str, t: float) -> str:
    ca, cb = _hex(a), _hex(b)
    return "#%02x%02x%02x" % tuple(int(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))


def wordmark() -> Text:
    t = Text()
    n = len(WORDMARK)
    for i, line in enumerate(WORDMARK):
        solid = _lerp("#c8ecff", ACCENT, i / (n - 1))
        for ch in line:
            if ch == "█":
                t.append(ch, Style(color=solid))
            elif ch != " ":
                t.append(ch, Style(color="#3a4560"))
            else:
                t.append(ch)
        if i < n - 1:
            t.append("\n")
    return t


def banner(size: int = 22, tagline: str = "AI orchestrator · terminal") -> Text:
    """Mark on the left, wordmark and tagline on the right, vertically centred."""
    mark = logo_mark(size).split("\n")
    right = wordmark().split("\n")
    right.append(Text(""))
    right.append(Text("  " + tagline, Style(color=MUTED, italic=True)))
    rows = max(len(mark), len(right))
    off = (rows - len(right)) // 2
    t = Text()
    for i in range(rows):
        t.append_text(mark[i] if i < len(mark) else Text(" " * size))
        t.append("   ")
        j = i - off
        if 0 <= j < len(right):
            t.append_text(right[j])
        if i < rows - 1:
            t.append("\n")
    return t


def mini() -> Text:
    """One-line logo for headers and the prompt."""
    t = Text()
    t.append("(", Style(color=ACCENT, bold=True))
    t.append("|", Style(color=MUTED, bold=True))
    t.append("<", Style(color=TEXT, bold=True))
    t.append(")", Style(color=ACCENT, bold=True))
    t.append(" ORK", Style(color=ACCENT_2, bold=True))
    return t


if __name__ == "__main__":
    from rich.console import Console
    Console().print(banner())
