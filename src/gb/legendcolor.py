"""Name a fill color in plain words and check legend text against it.

The map legend must describe the fill that is actually drawn. Hard-coding a
color word ("Green fill = ...") next to a fill constant drifts the moment the
constant changes, so legend text is built from :func:`color_word` and every
render runs :func:`legend_fill_mismatches` as a gate.

Usable as a script on a rendered PNG::

    python -m gb.legendcolor --png map.png --x 0.4 --y 0.5 --text "Gray fill = tagged states"

``--x``/``--y`` are fractions of the image width/height where the fill should
be sampled. Exit code 1 means the legend's color word does not match.
"""

from __future__ import annotations

import argparse
import colorsys
import re
import sys

# Canonical words and the spellings / near-synonyms accepted in legend text.
_SYNONYMS = {
    "gray": ("gray", "grey", "silver"),
    "white": ("white",),
    "black": ("black",),
    "red": ("red", "crimson"),
    "orange": ("orange",),
    "brown": ("brown", "tan", "beige", "sand"),
    "yellow": ("yellow", "gold"),
    "green": ("green", "olive", "sage"),
    "teal": ("teal", "cyan", "aqua", "turquoise"),
    "blue": ("blue", "navy"),
    "purple": ("purple", "violet", "lavender"),
    "pink": ("pink", "magenta"),
}
_WORD_TO_CANON = {w: canon for canon, words in _SYNONYMS.items() for w in words}
COLOR_WORDS = frozenset(_WORD_TO_CANON)

_FILL_PHRASE = re.compile(
    r"\b(?:(?:light|dark|pale|pastel|soft|muted)[\s-]+)?("
    + "|".join(sorted(COLOR_WORDS, key=len, reverse=True))
    + r")[\s-]+(?:fill|filled|shading|shaded)\b",
    re.IGNORECASE,
)


def _to_rgb(color: str | tuple[float, ...]) -> tuple[float, float, float]:
    if isinstance(color, str):
        h = color.strip().lstrip("#")
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) not in (6, 8) or not re.fullmatch(r"[0-9a-fA-F]+", h):
            raise ValueError(f"not a hex color: {color!r}")
        return tuple(int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]
    vals = tuple(float(v) for v in color[:3])
    if any(v > 1.0 for v in vals):
        vals = tuple(v / 255.0 for v in vals)
    return vals  # type: ignore[return-value]


def color_word(color: str | tuple[float, ...]) -> str:
    """Return a plain canonical color word ("gray", "green", ...) for a fill."""
    r, g, b = _to_rgb(color)
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.10 or (v - min(r, g, b)) < 0.04:
        if v >= 0.97:
            return "white"
        if v <= 0.15:
            return "black"
        return "gray"
    hue = h * 360.0
    if v <= 0.12:
        return "black"
    if hue < 15 or hue >= 340:
        return "red"
    if hue < 45:
        return "brown" if (v < 0.6 or s < 0.35) else "orange"
    if hue < 70:
        return "yellow"
    if hue < 165:
        return "green"
    if hue < 195:
        return "teal"
    if hue < 255:
        return "blue"
    if hue < 295:
        return "purple"
    return "pink"


def canonical(word: str) -> str | None:
    return _WORD_TO_CANON.get(word.lower())


def fill_phrases(text: str) -> list[str]:
    """Canonical color words that legend text claims as a fill ("X fill")."""
    return [_WORD_TO_CANON[m.group(1).lower()] for m in _FILL_PHRASE.finditer(text)]


def legend_fill_mismatches(text: str, fill: str | tuple[float, ...]) -> list[str]:
    """Problems where ``text`` names a fill color other than ``fill``.

    Empty list means the legend is consistent with the drawn fill.
    """
    actual = color_word(fill)
    problems = []
    for claimed in fill_phrases(text):
        if claimed != actual:
            problems.append(
                f"legend says '{claimed} fill' but the drawn fill is {actual}"
                f" ({fill if isinstance(fill, str) else tuple(fill)})"
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gb.legendcolor", description=__doc__.splitlines()[0])
    ap.add_argument("--text", required=True, help="Legend text to check")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--fill", help="Fill color hex, e.g. #E8E8E8")
    src.add_argument("--png", help="Rendered PNG to sample")
    ap.add_argument("--x", type=float, default=0.5, help="Sample x as a fraction of width")
    ap.add_argument("--y", type=float, default=0.5, help="Sample y as a fraction of height (from top)")
    args = ap.parse_args(argv)
    if args.png:
        from PIL import Image

        with Image.open(args.png) as im:
            im = im.convert("RGB")
            w, h = im.size
            fill: str | tuple[float, ...] = im.getpixel((int(args.x * (w - 1)), int(args.y * (h - 1))))
    else:
        fill = args.fill
    problems = legend_fill_mismatches(args.text, fill)
    if not fill_phrases(args.text):
        print(f"legendcolor: no '<color> fill' phrase in text; drawn fill is {color_word(fill)}")
        return 0
    for p in problems:
        print(f"legendcolor: FAIL {p}", file=sys.stderr)
    if not problems:
        print(f"legendcolor: OK legend fill word matches drawn fill ({color_word(fill)})")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
