"""Legend color words must match the fill the map actually draws."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from gb import mapdraw
from gb.legendcolor import color_word, fill_phrases, legend_fill_mismatches, main
from gb.mapdata import MapError, load_dataset
from gb.mapdraw import _tagged_states_blurb, build_figure

from test_map import TEST_INSETS, TEST_TAGGED_STATES, pileup_fixture

# A point inside western Kansas, away from fixture pins and badges.
KANSAS_PROBE = (-100.6, 38.9)


@pytest.mark.parametrize(
    ("color", "word"),
    [
        ("#E8E8E8", "gray"),
        ("#C5D5B4", "green"),
        ("#FFFFFF", "white"),
        ("#111111", "black"),
        ("#2E86C1", "blue"),
        ("#E67E22", "orange"),
        ("#8E44AD", "purple"),
        ((232, 232, 232), "gray"),
    ],
)
def test_color_word(color, word) -> None:
    assert color_word(color) == word


def test_fill_phrases_and_synonyms() -> None:
    assert fill_phrases("Light grey fill = tagged states") == ["gray"]
    assert fill_phrases("Green fill = tagged states") == ["green"]
    assert fill_phrases("Orange = under construction") == []


def test_check_flags_green_word_on_gray_fill() -> None:
    assert legend_fill_mismatches("Green fill = tagged states", "#E8E8E8")
    assert not legend_fill_mismatches("Gray fill = tagged states", "#E8E8E8")
    assert not legend_fill_mismatches("Green fill = tagged states", "#C5D5B4")


def test_cli_exit_codes() -> None:
    assert main(["--text", "Green fill = tagged", "--fill", "#E8E8E8"]) == 1
    assert main(["--text", "Gray fill = tagged", "--fill", "#E8E8E8"]) == 0


@pytest.mark.parametrize("fill", ["#C5D5B4", "#E8E8E8", "#9EC5E8"])
def test_blurb_names_the_fill(fill) -> None:
    text = _tagged_states_blurb(TEST_TAGGED_STATES, 0, fill)
    assert fill_phrases(text) == [color_word(fill)]
    assert not legend_fill_mismatches(text, fill)


def _rendered_pixel(render, lon: float, lat: float) -> tuple[int, int, int]:
    fig = render.fig
    fig.canvas.draw()
    buf = np.asarray(fig.canvas.buffer_rgba())
    national = next(a for a in fig.axes if a.get_xlim() == mapdraw.CONUS_XLIM)
    x, y = national.transData.transform((lon, lat))
    h = buf.shape[0]
    px = buf[int(round(h - y)), int(round(x))]
    return int(px[0]), int(px[1]), int(px[2])


@pytest.mark.parametrize("fill", [None, "#E8E8E8"])
def test_rendered_fill_matches_legend_text(tmp_path: Path, fill) -> None:
    sqlite, legend = pileup_fixture(tmp_path, count=15)
    dataset = load_dataset(sqlite, legend, tagged_states=TEST_TAGGED_STATES)
    render = build_figure(
        dataset,
        insets=TEST_INSETS,
        tagged_states=TEST_TAGGED_STATES,
        tagged_fill=fill,
        as_of="2026-09-01",
        dpi=60,
    )
    try:
        pixel = _rendered_pixel(render, *KANSAS_PROBE)
        legend_texts = [
            t.get_text() for ax in render.fig.axes for t in ax.texts if "fill" in t.get_text()
        ]
        assert legend_texts, "legend panel lost its fill line"
        for text in legend_texts:
            assert not legend_fill_mismatches(text, pixel), (text, pixel)
    finally:
        render.fig.clf()


def test_build_figure_fails_when_legend_word_drifts(tmp_path: Path, monkeypatch) -> None:
    """Regression: fill changed to gray while the legend still said green."""
    sqlite, legend = pileup_fixture(tmp_path, count=15)
    dataset = load_dataset(sqlite, legend, tagged_states=TEST_TAGGED_STATES)
    monkeypatch.setattr(
        mapdraw,
        "_tagged_states_blurb",
        lambda tagged, inset_count, tagged_fill=None: "Green fill = tagged states",
    )
    with pytest.raises(MapError, match="legend color QA failed"):
        build_figure(
            dataset,
            insets=TEST_INSETS,
            tagged_states=TEST_TAGGED_STATES,
            tagged_fill="#E8E8E8",
            as_of="2026-09-01",
            dpi=60,
        )
