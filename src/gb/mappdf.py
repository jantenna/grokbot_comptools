"""Letter PDF packet: page 1 is the map filling landscape letter; later pages are the numbered legend table."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Table,
    TableStyle,
)

from gb.mapdata import MapDataset, NumberedCampus


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "MapTitle",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=19,
            textColor=colors.HexColor("#1A1A1A"),
            spaceAfter=6,
        ),
        "body": ParagraphStyle(
            "MapBody",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=12,
            textColor=colors.HexColor("#333333"),
            alignment=TA_LEFT,
            spaceAfter=8,
        ),
        "heading": ParagraphStyle(
            "MapH2",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=15,
            textColor=colors.HexColor("#1A1A1A"),
            spaceBefore=4,
            spaceAfter=8,
        ),
        "cell": ParagraphStyle(
            "MapCell",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10,
            textColor=colors.HexColor("#222222"),
        ),
        "head": ParagraphStyle(
            "MapHead",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10,
            textColor=colors.HexColor("#111111"),
        ),
        "foot": ParagraphStyle(
            "MapFoot",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10,
            textColor=colors.HexColor("#555555"),
        ),
    }


def _lookup(raw: dict[str, str], *names: str) -> str:
    lower = {k.casefold(): v for k, v in raw.items()}
    for name in names:
        if name.casefold() in lower and lower[name.casefold()].strip():
            return lower[name.casefold()].strip()
    return ""


def _panel_for(n: int, dataset: MapDataset, inset_by_n: dict[int, str]) -> str:
    if n in inset_by_n:
        return inset_by_n[n]
    for campus in dataset.numbered:
        if campus.n == n:
            return "national"
    for campus in dataset.omitted:
        if campus.n == n:
            return campus.omit_reason or "omitted"
    return "omitted"


def legend_table_rows(
    dataset: MapDataset,
    inset_by_n: dict[int, str],
) -> list[list[str]]:
    numbered_by_n = {c.n: c for c in dataset.numbered}
    omitted_by_n = {c.n: c for c in dataset.omitted}
    rows: list[list[str]] = []
    seen: set[int] = set()
    for legend in dataset.legend_rows:
        n = legend.n
        if n is None:
            continue
        if n in seen:
            continue
        seen.add(n)
        campus: NumberedCampus | None = numbered_by_n.get(n) or omitted_by_n.get(n)
        name = (campus.project_name if campus else legend.project_name) or legend.project_name
        status = campus.status if campus else _lookup(legend.raw, "status", "stage")
        city = campus.city if campus and campus.city else _lookup(legend.raw, "city", "locality")
        if campus and campus.state:
            state = campus.state
        else:
            state = _lookup(legend.raw, "state", "st")
        rows.append(
            [
                str(n),
                name,
                status.replace("_", " "),
                city,
                state,
                _panel_for(n, dataset, inset_by_n),
            ]
        )
    rows.sort(key=lambda r: int(r[0]))
    return rows


def _write_map_page(png_path: Path, *, as_of: str) -> bytes:
    """Page 1: the figure fills landscape letter. Title lives on the PNG."""
    page = landscape(letter)
    buf = BytesIO()
    canvas = Canvas(buf, pagesize=page)
    canvas.setTitle(f"US points map — {as_of}")
    canvas.setAuthor("grokbot-comptools gb map")
    margin = 0.16 * inch
    max_w = page[0] - 2 * margin
    max_h = page[1] - 2 * margin
    iw, ih = ImageReader(str(png_path)).getSize()
    scale = min(max_w / float(iw), max_h / float(ih))
    dw, dh = float(iw) * scale, float(ih) * scale
    x = (page[0] - dw) / 2.0
    y = (page[1] - dh) / 2.0
    canvas.drawImage(
        str(png_path),
        x,
        y,
        width=dw,
        height=dh,
        preserveAspectRatio=True,
        mask="auto",
    )
    canvas.save()
    return buf.getvalue()


def write_map_pdf(
    path: Path,
    png_path: Path,
    dataset: MapDataset,
    *,
    as_of: str,
    inset_titles: list[str],
    inset_by_n: dict[int, str],
) -> None:
    del inset_titles  # titles live on the PNG inset panels, not a text cover
    path.parent.mkdir(parents=True, exist_ok=True)
    styles = _styles()
    page = landscape(letter)

    table_buf = BytesIO()
    doc = SimpleDocTemplate(
        table_buf,
        pagesize=page,
        leftMargin=0.45 * inch,
        rightMargin=0.45 * inch,
        topMargin=0.38 * inch,
        bottomMargin=0.38 * inch,
        title=f"US points map — {as_of}",
        author="grokbot-comptools gb map",
    )
    story: list = [
        Paragraph("Numbered legend", styles["heading"]),
        Paragraph(
            "Integers in column n. Rows marked no pin, or with no matching sqlite lon/lat, "
            "are omitted from the map and listed with that reason.",
            styles["body"],
        ),
    ]
    table_data = [
        [Paragraph(h, styles["head"]) for h in ("#", "Project", "Status", "City", "State", "Map")]
    ]
    for row in legend_table_rows(dataset, inset_by_n):
        table_data.append([Paragraph(cell or "—", styles["cell"]) for cell in row])

    table = Table(
        table_data,
        colWidths=[0.45 * inch, 3.4 * inch, 1.4 * inch, 1.6 * inch, 0.7 * inch, 2.3 * inch],
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9D3C5")),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#B0A898")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.white, colors.HexColor("#F7F4EE")],
                ),
            ]
        )
    )
    story.append(table)
    doc.build(story)

    writer = PdfWriter()
    writer.append(PdfReader(BytesIO(_write_map_page(png_path, as_of=as_of))))
    writer.append(PdfReader(BytesIO(table_buf.getvalue())))
    writer.add_metadata(
        {
            "/Title": f"US points map — {as_of}",
            "/Author": "grokbot-comptools gb map",
        }
    )
    with path.open("wb") as handle:
        writer.write(handle)
