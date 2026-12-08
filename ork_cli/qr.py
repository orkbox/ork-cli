"""QR codes drawn with half blocks (two modules per character cell)."""

from __future__ import annotations

from rich.text import Text


def qr_text(data: str, border: int = 2) -> Text:
    import segno

    qr = segno.make(data, error="m")
    rows = [list(r) for r in qr.matrix_iter(scale=1, border=border)]
    if len(rows) % 2:
        rows.append([0] * len(rows[0]))
    t = Text()
    # dark modules black on a white background, so phones can scan it on dark terminals
    for y in range(0, len(rows), 2):
        for top, bot in zip(rows[y], rows[y + 1]):
            ch = {(0, 0): " ", (1, 0): "▀", (0, 1): "▄", (1, 1): "█"}[(bool(top), bool(bot))]
            t.append(ch, style="black on white")
        t.append("\n")
    return t
