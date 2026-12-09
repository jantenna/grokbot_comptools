"""CONUS points map with caller-supplied metro insets and a hard badge-overlap gate.

Insets, when passed (max 3), pull dense metros off the national map. Isolated
campuses stay numbered on CONUS. ConnectionPatch leaders, leftover auto-clusters,
and CONUS-wide pack-spokes are not used. Short leaders inside an inset are
allowed only when a local pack is required so numbers stay readable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.patches import FancyBboxPatch, PathPatch, Rectangle
from matplotlib.path import Path as MplPath

from gb.legendcolor import color_word, legend_fill_mismatches
from gb.mapdata import (
    MapDataset,
    MapError,
    NumberedCampus,
    StatusDot,
    load_state_features,
)


STATUS_COLORS = {
    "under_construction": "#E67E22",
    "entitled": "#C9A227",
    "announced": "#2E86C1",
    "fit_out": "#8E44AD",
    "paused": "#4A4A4A",
    "operational": "#C5C5C5",
    "unknown": "#7F8C8D",
}

TAGGED_FILL = "#C5D5B4"
OTHER_FILL = "#EFE8DA"
STATE_EDGE = "#7A7468"
FIG_FACE = "#F7F4EE"
INSET_FACE = "#FBF9F4"

BADGE_RADIUS_PT = 8.0
BADGE_PAD_PT = 5.0
DPI_DEFAULT = 220
FIGSIZE = (15.2, 11.0)
MIN_PNG_WIDTH = 3300

INSET_LETTERS = ("A", "B", "C")
MAX_INSETS = 3


@dataclass(frozen=True)
class InsetSpec:
    """Caller-supplied metro inset: KEY + title + lon/lat box."""

    key: str
    title: str
    lon0: float
    lon1: float
    lat0: float
    lat1: float

    @property
    def box(self) -> tuple[float, float, float, float]:
        return (self.lon0, self.lon1, self.lat0, self.lat1)


def parse_inset_spec(raw: str) -> InsetSpec:
    """Parse ``KEY:TITLE:lon0,lon1,lat0,lat1`` (title may contain spaces / slashes)."""
    text = str(raw or "").strip()
    parts = text.split(":", 2)
    if len(parts) != 3:
        raise MapError(
            "inset must be KEY:TITLE:lon0,lon1,lat0,lat1 "
            "(example: chicago:Chicago:-88.60,-87.15,41.40,43.50)"
        )
    key, title, coords = (p.strip() for p in parts)
    numbers = [item.strip() for item in coords.split(",")]
    if not key or not title or len(numbers) != 4:
        raise MapError(
            "inset must be KEY:TITLE:lon0,lon1,lat0,lat1 "
            "(example: chicago:Chicago:-88.60,-87.15,41.40,43.50)"
        )
    try:
        lon0, lon1, lat0, lat1 = (float(item) for item in numbers)
    except ValueError as exc:
        raise MapError(f"inset {key!r} has non-numeric lon/lat bounds") from exc
    if lon0 > lon1:
        lon0, lon1 = lon1, lon0
    if lat0 > lat1:
        lat0, lat1 = lat1, lat0
    return InsetSpec(key=key, title=title, lon0=lon0, lon1=lon1, lat0=lat0, lat1=lat1)


def parse_inset_list(values: Sequence[str] | None) -> list[InsetSpec]:
    if not values:
        return []
    if len(values) > MAX_INSETS:
        raise MapError(f"--inset may be repeated at most {MAX_INSETS} times")
    specs = [parse_inset_spec(item) for item in values]
    keys = [spec.key.casefold() for spec in specs]
    if len(keys) != len(set(keys)):
        raise MapError("duplicate --inset KEY values")
    return specs


@dataclass(frozen=True)
class BadgeCircle:
    n: int
    x: float
    y: float
    r: float
    panel: str


@dataclass
class PlacedBadge:
    campus: NumberedCampus
    panel: str
    lon: float
    lat: float
    packed: bool
    true_lon: float
    true_lat: float
    draw_leader: bool = False


@dataclass
class InsetPlan:
    key: str
    title: str
    letter: str
    lon0: float
    lon1: float
    lat0: float
    lat1: float
    campuses: list[NumberedCampus] = field(default_factory=list)


@dataclass
class MapRender:
    fig: Figure
    circles: list[BadgeCircle]
    insets: list[InsetPlan]
    overlaps: list[tuple[BadgeCircle, BadgeCircle]]
    dpi: int
    placed: list[PlacedBadge] = field(default_factory=list)


def badge_radius_px(dpi: float) -> float:
    return BADGE_RADIUS_PT * float(dpi) / 72.0


def pack_padding_px(dpi: float) -> float:
    return BADGE_PAD_PT * float(dpi) / 72.0


def circles_overlap(a: BadgeCircle, b: BadgeCircle, slack: float = 0.75) -> bool:
    dx = a.x - b.x
    dy = a.y - b.y
    limit = a.r + b.r - slack
    return dx * dx + dy * dy < limit * limit


def overlapping_pairs(circles: Sequence[BadgeCircle]) -> list[tuple[BadgeCircle, BadgeCircle]]:
    hits: list[tuple[BadgeCircle, BadgeCircle]] = []
    items = list(circles)
    for i, left in enumerate(items):
        for right in items[i + 1 :]:
            if circles_overlap(left, right):
                hits.append((left, right))
    return hits


def _in_box(lon: float, lat: float, box: tuple[float, float, float, float]) -> bool:
    lon0, lon1, lat0, lat1 = box
    return lon0 <= lon <= lon1 and lat0 <= lat <= lat1


def plan_insets(
    numbered: Sequence[NumberedCampus],
    insets: Sequence[InsetSpec] | None = None,
    *,
    enable_insets: bool = True,
) -> tuple[list[InsetPlan], list[NumberedCampus]]:
    if not enable_insets or not insets:
        return [], list(numbered)

    remaining = list(numbered)
    plans: list[InsetPlan] = []
    used: set[int] = set()

    for spec in insets:
        members = [c for c in remaining if _in_box(c.lon, c.lat, spec.box)]
        if len(members) < 2:
            continue
        if len(plans) >= MAX_INSETS:
            break
        letter = INSET_LETTERS[len(plans)]
        plans.append(
            InsetPlan(
                key=spec.key,
                title=f"{letter}  {spec.title}",
                letter=letter,
                lon0=spec.lon0,
                lon1=spec.lon1,
                lat0=spec.lat0,
                lat1=spec.lat1,
                campuses=sorted(members, key=lambda c: c.n),
            )
        )
        used.update(id(c) for c in members)

    isolated = [c for c in numbered if id(c) not in used]
    isolated.sort(key=lambda c: c.n)
    return plans, isolated


def _geometry_to_paths(geom: dict) -> list[MplPath]:
    kind = geom.get("type")
    coords = geom.get("coordinates") or []
    paths: list[MplPath] = []
    if kind == "Polygon":
        paths.append(MplPath([(p[0], p[1]) for p in coords[0]]))
    elif kind == "MultiPolygon":
        for poly in coords:
            if poly:
                paths.append(MplPath([(p[0], p[1]) for p in poly[0]]))
    return paths


def draw_states(
    ax: Axes,
    tagged_states: frozenset[str] | None = None,
    tagged_fill: str | None = None,
) -> None:
    tagged = tagged_states or frozenset()
    tagged_color = tagged_fill or TAGGED_FILL
    for abbr, geom in load_state_features():
        fill = tagged_color if (tagged and abbr in tagged) else OTHER_FILL
        for path in _geometry_to_paths(geom):
            ax.add_patch(
                PathPatch(
                    path,
                    facecolor=fill,
                    edgecolor=STATE_EDGE,
                    linewidth=0.45,
                    zorder=1,
                )
            )
    ax.set_xlim(CONUS_XLIM)
    ax.set_ylim(CONUS_YLIM)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_color("#B0A898")
        spine.set_linewidth(0.6)
    ax.set_facecolor("#F4F1EA")


def drawn_tagged_fill(ax: Axes, tagged_fill: str | None = None) -> tuple[float, ...]:
    """Facecolor actually set on the axes' tagged-state patches (not the constant)."""
    from matplotlib.colors import to_rgba

    want = to_rgba(tagged_fill or TAGGED_FILL)
    other = to_rgba(OTHER_FILL)
    for patch in ax.patches:
        fc = tuple(patch.get_facecolor())
        if isinstance(patch, PathPatch) and fc != other:
            return fc
    return want


CONUS_XLIM = (-125.2, -66.4)
CONUS_YLIM = (24.3, 49.6)


def _dedupe_dots(dots: Sequence[StatusDot], min_deg: float = 0.012) -> list[StatusDot]:
    """Keep one marker when many sites share a display-scale pileup."""
    kept: list[StatusDot] = []
    for dot in dots:
        if any(
            abs(dot.lon - other.lon) < min_deg and abs(dot.lat - other.lat) < min_deg
            for other in kept
        ):
            continue
        kept.append(dot)
    return kept


def draw_dots(ax: Axes, dots: Sequence[StatusDot], *, scale: float = 1.0) -> None:
    dots = _dedupe_dots(dots)
    ops = [d for d in dots if d.operational]
    pipe = [d for d in dots if not d.operational]
    if ops:
        ax.scatter(
            [d.lon for d in ops],
            [d.lat for d in ops],
            s=4.5 * scale,
            c=STATUS_COLORS["operational"],
            linewidths=0,
            zorder=3,
        )
    by_status: dict[str, list[StatusDot]] = {}
    for dot in pipe:
        by_status.setdefault(dot.status, []).append(dot)
    for status, group in by_status.items():
        ax.scatter(
            [d.lon for d in group],
            [d.lat for d in group],
            s=16.0 * scale,
            c=STATUS_COLORS.get(status, STATUS_COLORS["unknown"]),
            edgecolors="white",
            linewidths=0.25,
            zorder=4,
        )


def _grid_positions(
    n: int,
    *,
    origin: tuple[float, float],
    spacing: float,
    cols: int,
) -> list[tuple[float, float]]:
    rows = math.ceil(n / cols)
    ox, oy = origin
    out: list[tuple[float, float]] = []
    for i in range(n):
        r, c = divmod(i, cols)
        out.append((ox + c * spacing, oy + (rows - 1 - r) * spacing))
    return out


def _union_find_display_clusters(
    points: Sequence[tuple[float, float]],
    min_sep: float,
) -> list[list[int]]:
    """Group only campuses that collide at true display coordinates."""
    parent = list(range(len(points)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    sep2 = min_sep * min_sep
    for i, (x0, y0) in enumerate(points):
        for j in range(i + 1, len(points)):
            x1, y1 = points[j]
            dx, dy = x0 - x1, y0 - y1
            if dx * dx + dy * dy < sep2:
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(len(points)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _pack_local_cluster(
    ax: Axes,
    campuses: Sequence[NumberedCampus],
    points: Sequence[tuple[float, float]],
    *,
    panel: str,
    radius_px: float,
    pad_px: float,
    min_sep: float,
    minx: float,
    maxx: float,
    miny: float,
    maxy: float,
) -> list[PlacedBadge]:
    n = len(campuses)
    if n > 8:
        extra = 36.0
        min_sep = 2.0 * radius_px + pad_px * 1.55
        # Prefer extra columns so 2-digit badges can use a wide Chicago panel.
        cols = max(math.ceil(math.sqrt(n)), math.ceil(n / 3.0))
    elif n <= 3:
        extra = 16.0
        cols = max(1, math.ceil(math.sqrt(n)))
    else:
        extra = 8.0
        cols = max(1, math.ceil(math.sqrt(n)))
    spacing = min_sep + extra
    rows = math.ceil(n / cols)
    need_w = (cols - 1) * spacing
    need_h = (rows - 1) * spacing
    avail_w = max(1.0, maxx - minx)
    avail_h = max(1.0, maxy - miny)
    if need_w > avail_w or need_h > avail_h:
        spacing = min(avail_w / max(cols - 1, 1), avail_h / max(rows - 1, 1))
        spacing = max(spacing, min_sep)
        need_w = (cols - 1) * spacing
        need_h = (rows - 1) * spacing

    cx = sum(p[0] for p in points) / n
    cy = sum(p[1] for p in points) / n
    pileup = all((x - cx) ** 2 + (y - cy) ** 2 <= (2.2 * radius_px) ** 2 for x, y in points)

    origin_x = min(max(cx - need_w / 2.0, minx), maxx - need_w)
    if pileup:
        origin_y = min(max(cy + radius_px + 12.0, miny), maxy - need_h)
    else:
        origin_y = min(max(cy - need_h / 2.0, miny), maxy - need_h)
    disp_pts = _grid_positions(n, origin=(origin_x, origin_y), spacing=spacing, cols=cols)

    allow_leader = panel != "national" and not pileup
    inv = ax.transData.inverted()
    placed: list[PlacedBadge] = []
    for campus, (px, py) in zip(campuses, disp_pts, strict=True):
        lon, lat = inv.transform((px, py))
        placed.append(
            PlacedBadge(
                campus=campus,
                panel=panel,
                lon=float(lon),
                lat=float(lat),
                packed=True,
                true_lon=campus.lon,
                true_lat=campus.lat,
                draw_leader=allow_leader,
            )
        )
    return placed


def place_badges_in_axes(
    ax: Axes,
    campuses: Sequence[NumberedCampus],
    *,
    panel: str,
    radius_px: float,
    pad_px: float,
) -> list[PlacedBadge]:
    if not campuses:
        return []
    bbox = ax.get_window_extent()
    margin = radius_px + 10.0
    minx, maxx = bbox.x0 + margin, bbox.x1 - margin
    miny, maxy = bbox.y0 + margin, bbox.y1 - margin

    geo_disp = [tuple(float(v) for v in ax.transData.transform((c.lon, c.lat))) for c in campuses]
    min_sep = 2.0 * radius_px + pad_px

    placed: list[PlacedBadge] = []
    for idxs in _union_find_display_clusters(geo_disp, min_sep):
        if len(idxs) == 1:
            campus = campuses[idxs[0]]
            placed.append(
                PlacedBadge(
                    campus=campus,
                    panel=panel,
                    lon=campus.lon,
                    lat=campus.lat,
                    packed=False,
                    true_lon=campus.lon,
                    true_lat=campus.lat,
                    draw_leader=False,
                )
            )
            continue
        group = [campuses[i] for i in idxs]
        pts = [geo_disp[i] for i in idxs]
        placed.extend(
            _pack_local_cluster(
                ax,
                group,
                pts,
                panel=panel,
                radius_px=radius_px,
                pad_px=pad_px,
                min_sep=min_sep,
                minx=minx,
                maxx=maxx,
                miny=miny,
                maxy=maxy,
            )
        )

    if panel == "national":
        for item in placed:
            item.draw_leader = False
    placed.sort(key=lambda item: item.campus.n)
    return placed


def _draw_badge_artists(
    ax: Axes,
    placed: Sequence[PlacedBadge],
    *,
    fontsize: float,
) -> list[tuple[int, str, object]]:
    artists: list[tuple[int, str, object]] = []
    for item in placed:
        if item.draw_leader:
            dx = item.lon - item.true_lon
            dy = item.lat - item.true_lat
            if dx * dx + dy * dy > 1e-12:
                ax.plot(
                    [item.true_lon, item.lon],
                    [item.true_lat, item.lat],
                    color="#2B2B2B",
                    linewidth=0.55,
                    solid_capstyle="round",
                    zorder=7,
                )
        text = ax.annotate(
            str(item.campus.n),
            xy=(item.lon, item.lat),
            ha="center",
            va="center",
            fontsize=fontsize,
            fontweight="bold",
            color="#111111",
            zorder=10,
            bbox={
                "boxstyle": "circle,pad=0.22",
                "facecolor": "white",
                "edgecolor": "#111111",
                "linewidth": 0.85,
            },
        )
        artists.append((item.campus.n, item.panel, text))
    return artists


def _circles_from_artists(
    fig: Figure,
    artists: Sequence[tuple[int, str, object]],
) -> list[BadgeCircle]:
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    circles: list[BadgeCircle] = []
    for n, panel, artist in artists:
        bbox = artist.get_window_extent(renderer)
        radius = max(bbox.width, bbox.height) / 2.0
        circles.append(
            BadgeCircle(
                n=n,
                x=(bbox.x0 + bbox.x1) / 2.0,
                y=(bbox.y0 + bbox.y1) / 2.0,
                r=radius,
                panel=panel,
            )
        )
    return circles


def _layout_axes(fig: Figure, inset_count: int) -> tuple[Axes, list[Axes], Axes]:
    legend = fig.add_axes((0.775, 0.36, 0.205, 0.57))
    if inset_count <= 0:
        national = fig.add_axes((0.035, 0.07, 0.725, 0.86))
        return national, [], legend
    national = fig.add_axes((0.035, 0.355, 0.725, 0.575))
    y0, height = 0.045, 0.265
    if inset_count == 3:
        # B Chicago (middle) gets extra width so 2-digit packed badges do not collide.
        widths = (0.195, 0.310, 0.195)
        gap = 0.016
        x = 0.035
        insets = []
        for width in widths:
            insets.append(fig.add_axes((x, y0, width, height)))
            x += width + gap
        return national, insets, legend
    width = 0.225
    gap = 0.018
    left0 = 0.035
    insets = [fig.add_axes((left0 + i * (width + gap), y0, width, height)) for i in range(inset_count)]
    return national, insets, legend


def _tagged_states_blurb(
    tagged_states: frozenset[str] | None,
    inset_count: int,
    tagged_fill: str | None = None,
) -> str:
    inset_line = (
        "Dense metros use caller-supplied\ninset panels (boxed on CONUS).\n"
        if inset_count
        else "No metro insets — badges stay\non the national map.\n"
    )
    if tagged_states:
        ordered = " ".join(sorted(tagged_states))
        # The color word is derived from the fill that draw_states paints,
        # never hard-coded, so the legend cannot drift from the map.
        word = color_word(tagged_fill or TAGGED_FILL).capitalize()
        return (
            f"{word} fill = tagged states\n({ordered}).\n\n"
            "White numbered badges = tagged-state\n"
            "points with real\n"
            f"lon/lat. {inset_line}"
            "Unnumbered colored dots = other US\n"
            "points. Names are not on the map."
        )
    return (
        "No tagged-state fill.\n\n"
        "White numbered badges = every legend\n"
        "integer that joins a sqlite row with\n"
        f"valid US lon/lat. {inset_line}"
        "Unnumbered colored dots = other US\n"
        "points. Names are not on the map."
    )


def _tint(color: str, amount: float) -> tuple[float, float, float]:
    """Blend ``color`` toward white by ``amount`` (0 = unchanged, 1 = white)."""
    from matplotlib.colors import to_rgb

    return tuple(c + (1.0 - c) * amount for c in to_rgb(color))  # type: ignore[return-value]


def draw_legend_panel(
    ax: Axes,
    tagged_states: frozenset[str] | None = None,
    inset_count: int = 0,
    tagged_fill: str | None = None,
) -> str:
    """Draw the side legend and return its tagged-states text for QA."""
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.set_facecolor(FIG_FACE)
    ax.text(0.0, 0.98, "Status (color)", fontsize=9.2, fontweight="bold", va="top")
    rows = (
        ("under_construction", "Under construction", 18.0),
        ("entitled", "Entitled", 18.0),
        ("announced", "Announced", 18.0),
        ("fit_out", "Fit-out", 18.0),
        ("paused", "Paused", 18.0),
        ("operational", "Operational (tiny)", 5.5),
    )
    y = 0.90
    for key, label, size in rows:
        ax.scatter([0.06], [y], s=size, c=STATUS_COLORS[key], zorder=2, edgecolors="white", linewidths=0.2)
        ax.text(0.13, y, label, fontsize=8.0, va="center")
        y -= 0.075

    if tagged_states:
        box_color = _tint(tagged_fill or TAGGED_FILL, 0.55)
        edge_color = STATE_EDGE
    else:
        box_color = "#EDE7DA"
        edge_color = "#B0A898"
    ax.add_patch(
        FancyBboxPatch(
            (0.0, 0.08),
            0.98,
            0.36,
            boxstyle="round,pad=0.012,rounding_size=0.02",
            facecolor=box_color,
            edgecolor=edge_color,
            linewidth=0.6,
        )
    )
    heading = "Tagged states" if tagged_states else "Numbering"
    ax.text(0.04, 0.40, heading, fontsize=9.2, fontweight="bold", va="top")
    if tagged_states:
        # Swatch drawn with the exact fill used on the map.
        ax.add_patch(
            Rectangle(
                (0.80, 0.355),
                0.12,
                0.045,
                facecolor=tagged_fill or TAGGED_FILL,
                edgecolor=STATE_EDGE,
                linewidth=0.45,
            )
        )
    blurb = _tagged_states_blurb(tagged_states, inset_count, tagged_fill)
    ax.text(
        0.04,
        0.33,
        blurb,
        fontsize=7.2,
        va="top",
        linespacing=1.28,
        color="#2A2A2A",
    )
    return blurb


def _label_inset_box(national: Axes, plan: InsetPlan) -> None:
    """Small boxed metro on CONUS labeled A/B/C. No connector."""
    national.add_patch(
        Rectangle(
            (plan.lon0, plan.lat0),
            plan.lon1 - plan.lon0,
            plan.lat1 - plan.lat0,
            fill=False,
            edgecolor="#333333",
            linewidth=0.9,
            zorder=6,
        )
    )
    national.annotate(
        plan.letter,
        xy=((plan.lon0 + plan.lon1) / 2.0, plan.lat1),
        xytext=(0, 3),
        textcoords="offset points",
        ha="center",
        va="bottom",
        fontsize=7.2,
        fontweight="bold",
        color="#111111",
        zorder=8,
        bbox={
            "boxstyle": "square,pad=0.16",
            "facecolor": "white",
            "edgecolor": "#333333",
            "linewidth": 0.7,
        },
    )


def _style_inset(
    ax: Axes,
    plan: InsetPlan,
    tagged_states: frozenset[str] | None = None,
    tagged_fill: str | None = None,
) -> None:
    draw_states(ax, tagged_states, tagged_fill)
    ax.set_xlim(plan.lon0, plan.lon1)
    ax.set_ylim(plan.lat0, plan.lat1)
    ax.set_aspect("equal", adjustable="box")
    ax.set_title(plan.title, fontsize=8.4, pad=3.0, loc="left", color="#222")
    ax.set_facecolor(INSET_FACE)
    for spine in ax.spines.values():
        spine.set_color("#333333")
        spine.set_linewidth(1.05)


def build_figure(
    dataset: MapDataset,
    *,
    enable_insets: bool = True,
    insets: Sequence[InsetSpec] | None = None,
    tagged_states: frozenset[str] | None = None,
    tagged_fill: str | None = None,
    as_of: str,
    dpi: int = DPI_DEFAULT,
    figsize: tuple[float, float] = FIGSIZE,
) -> MapRender:
    plans, isolated = plan_insets(dataset.numbered, insets, enable_insets=enable_insets)
    fig = plt.figure(figsize=figsize, dpi=dpi, facecolor=FIG_FACE)
    national, inset_axes, legend_ax = _layout_axes(fig, len(plans))
    draw_states(national, tagged_states, tagged_fill)
    draw_dots(national, dataset.dots, scale=1.0)
    legend_text = draw_legend_panel(
        legend_ax, tagged_states, inset_count=len(plans), tagged_fill=tagged_fill
    )
    if tagged_states:
        problems = legend_fill_mismatches(legend_text, drawn_tagged_fill(national, tagged_fill))
        if problems:
            plt.close(fig)
            raise MapError("legend color QA failed: " + "; ".join(problems), code=2)

    if tagged_states:
        title = "US points map · numbered points = tagged states"
    else:
        title = "US points map · numbered points"
    fig.text(
        0.035,
        0.965,
        title,
        fontsize=13.5,
        fontweight="bold",
        color="#1A1A1A",
    )
    if plans:
        inset_note = "Dense metros are caller-supplied inset panels (not leader-line rings)"
    else:
        inset_note = "No metro insets — badges stay on the national map"
    fig.text(
        0.035,
        0.008,
        (
            f"As-of {as_of}  ·  Names are not on the map — numbers match the PDF legend table  ·  "
            f"{inset_note}"
        ),
        fontsize=7.4,
        color="#444444",
    )

    fig.canvas.draw()
    radius_px = badge_radius_px(dpi)
    pad_px = pack_padding_px(dpi)
    artists: list[tuple[int, str, object]] = []
    all_placed: list[PlacedBadge] = []

    if enable_insets:
        national_placed = place_badges_in_axes(
            national,
            isolated,
            panel="national",
            radius_px=radius_px,
            pad_px=pad_px,
        )
        all_placed.extend(national_placed)
        artists.extend(_draw_badge_artists(national, national_placed, fontsize=8.2))
    else:
        # Intentionally stack at true coordinates so the QA gate can fail.
        for campus in dataset.numbered:
            stacked = PlacedBadge(
                campus=campus,
                panel="national",
                lon=campus.lon,
                lat=campus.lat,
                packed=False,
                true_lon=campus.lon,
                true_lat=campus.lat,
            )
            all_placed.append(stacked)
            artists.extend(_draw_badge_artists(national, [stacked], fontsize=8.2))

    for plan, iax in zip(plans, inset_axes, strict=True):
        _style_inset(iax, plan, tagged_states, tagged_fill)
        local_dots = [
            d
            for d in dataset.dots
            if plan.lon0 <= d.lon <= plan.lon1 and plan.lat0 <= d.lat <= plan.lat1
        ]
        draw_dots(iax, local_dots, scale=1.35)
        fig.canvas.draw()
        placed = place_badges_in_axes(
            iax,
            plan.campuses,
            panel=plan.key,
            radius_px=radius_px,
            pad_px=pad_px,
        )
        all_placed.extend(placed)
        artists.extend(_draw_badge_artists(iax, placed, fontsize=8.6))
        _label_inset_box(national, plan)

    circles = _circles_from_artists(fig, artists)
    return MapRender(
        fig=fig,
        circles=circles,
        insets=plans,
        overlaps=overlapping_pairs(circles),
        dpi=dpi,
        placed=all_placed,
    )


def save_png(render: MapRender, path) -> None:
    render.fig.savefig(
        path,
        dpi=render.dpi,
        facecolor=render.fig.get_facecolor(),
        edgecolor="none",
        bbox_inches=None,
    )
