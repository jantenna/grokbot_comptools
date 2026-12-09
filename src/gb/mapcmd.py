"""CLI orchestration for `gb map`."""

from __future__ import annotations

import sys
from argparse import Namespace
from datetime import date
from pathlib import Path

from gb.mapdata import MapError, load_dataset, parse_tagged_states
from gb.mapdraw import InsetSpec, MapRender, build_figure, parse_inset_list, save_png
from gb.mappdf import write_map_pdf


def png_pixel_width(path: Path) -> int:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise MapError(f"not a PNG: {path}")
    return int.from_bytes(data[16:20], "big")


def export_map(
    sqlite: Path,
    legend_csv: Path,
    png: Path | None,
    pdf: Path | None,
    *,
    enable_insets: bool = True,
    insets: list[InsetSpec] | None = None,
    tagged_states: frozenset[str] | None = None,
    tagged_fill: str | None = None,
    as_of: str | None = None,
    dpi: int = 220,
) -> tuple[int, MapRender]:
    """Render, run the overlap QA gate, and write outputs only on success."""
    dataset = load_dataset(sqlite, legend_csv, tagged_states=tagged_states)
    as_of_s = as_of or date.today().isoformat()
    render = build_figure(
        dataset,
        enable_insets=enable_insets,
        insets=insets,
        tagged_states=tagged_states,
        tagged_fill=tagged_fill,
        as_of=as_of_s,
        dpi=dpi,
    )
    if render.overlaps:
        pairs = ", ".join(
            f"{a.n}/{b.n} ({a.panel}+{b.panel})" for a, b in render.overlaps[:12]
        )
        print(
            f"gb map: overlap QA failed ({len(render.overlaps)} pair(s)): {pairs}",
            file=sys.stderr,
        )
        render.fig.clf()
        return 2, render

    if png is not None:
        png.parent.mkdir(parents=True, exist_ok=True)
        save_png(render, png)
        width = png_pixel_width(png)
        if width < 3300:
            print(
                f"gb map: PNG width {width}px is below the 3300px print gate",
                file=sys.stderr,
            )
            png.unlink(missing_ok=True)
            render.fig.clf()
            return 2, render

    if pdf is not None:
        if png is None or not png.is_file():
            print("gb map: PDF requires a successful PNG", file=sys.stderr)
            render.fig.clf()
            return 1, render
        inset_by_n = {c.n: plan.title for plan in render.insets for c in plan.campuses}
        write_map_pdf(
            pdf,
            png,
            dataset,
            as_of=as_of_s,
            inset_titles=[p.title for p in render.insets],
            inset_by_n=inset_by_n,
        )

    if png is not None and pdf is not None:
        print(f"gb map: wrote {png} ({png_pixel_width(png)}px) and {pdf}")
    elif png is not None:
        print(f"gb map: wrote {png} ({png_pixel_width(png)}px)")
    return 0, render


def parse_fill(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    from matplotlib.colors import is_color_like

    v = value.strip()
    if not is_color_like(v):
        raise MapError(f"--tagged-fill is not a color: {value!r}")
    return v


def cmd_map(args: Namespace) -> int:
    sqlite = Path(args.sqlite)
    legend = Path(args.legend_csv)
    png = Path(args.png)
    pdf = Path(args.pdf)
    as_of = getattr(args, "as_of", None)
    render: MapRender | None = None
    try:
        tagged = parse_tagged_states(getattr(args, "tagged_states", None))
        insets = parse_inset_list(getattr(args, "insets", None))
        tagged_fill = parse_fill(getattr(args, "tagged_fill", None))
        code, render = export_map(
            sqlite,
            legend,
            png,
            pdf,
            enable_insets=True,
            insets=insets,
            tagged_states=tagged,
            tagged_fill=tagged_fill,
            as_of=as_of,
        )
    except MapError as exc:
        print(f"gb map: {exc}", file=sys.stderr)
        return int(exc.code)
    finally:
        if render is not None:
            render.fig.clf()
    return code
