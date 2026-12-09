"""Tabular digests for CSV / Excel — schema + samples, not whole workbooks."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from gb.digest import DigestResult, format_human, truncation_note, write_digest

TABLE_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls"}


class TableError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def list_sheet_names(path: Path) -> list[str]:
    import pandas as pd

    suffix = path.suffix.lower()
    if suffix not in {".xlsx", ".xlsm", ".xls"}:
        raise TableError(f"--list-sheets requires an Excel file, got {suffix or 'no suffix'}")
    return list(pd.ExcelFile(path).sheet_names)


def read_frame(
    path: Path,
    *,
    sheet: str | int | None,
    max_read_rows: int | None,
    sheet_names: list[str] | None = None,
) -> tuple[object, str]:
    """Read one table. For Excel, ``sheet_names`` (if given) is filled with all sheet names."""
    import pandas as pd

    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        sep = "\t" if suffix == ".tsv" else ","
        df = pd.read_csv(path, sep=sep, nrows=max_read_rows)
        return df, "csv"
    if suffix in {".xlsx", ".xlsm", ".xls"}:
        sheet_name: str | int = 0 if sheet is None else sheet
        with pd.ExcelFile(path) as book:
            if sheet_names is not None:
                sheet_names.extend(str(n) for n in book.sheet_names)
            df = pd.read_excel(book, sheet_name=sheet_name, nrows=max_read_rows)
        return df, f"sheet:{sheet_name}"
    raise TableError(
        f"unsupported table type {suffix!r}; expected one of {sorted(TABLE_SUFFIXES)}"
    )


def schema_markdown(df: object) -> str:
    import pandas as pd

    assert isinstance(df, pd.DataFrame)
    lines = [
        f"rows: {len(df)}",
        f"columns: {len(df.columns)}",
        "",
        "| # | column | dtype | non_null | nulls | sample_values |",
        "|---|--------|-------|----------|-------|---------------|",
    ]
    for i, col in enumerate(df.columns):
        series = df[col]
        non_null = int(series.notna().sum())
        nulls = int(series.isna().sum())
        samples = series.dropna().astype(str).head(3).tolist()
        sample_s = ", ".join(s.replace("|", "\\|")[:40] for s in samples) or "—"
        lines.append(
            f"| {i + 1} | `{col}` | {series.dtype} | {non_null} | {nulls} | {sample_s} |"
        )
    return "\n".join(lines)


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(round(float(v), 4))


def stats_markdown(df: object, *, max_levels: int = 12, top: int = 5) -> str:
    """Compact per-column stats: numeric min/median/max/sum, low-cardinality value counts."""
    import pandas as pd

    assert isinstance(df, pd.DataFrame)
    num_rows: list[str] = []
    cat_rows: list[str] = []
    for col in df.columns:
        series = df[col].dropna()
        if series.empty:
            continue
        if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            num_rows.append(
                f"| `{col}` | {_num(series.min())} | {_num(series.median())} | "
                f"{_num(series.max())} | {_num(series.sum())} |"
            )
        elif series.nunique() <= max_levels:
            counts = series.astype(str).value_counts().head(top)
            cat_rows.append(
                f"| `{col}` | " + ", ".join(f"{k} ({v})" for k, v in counts.items()).replace("|", "\\|") + " |"
            )
    parts: list[str] = []
    if num_rows:
        parts.append(
            "| column | min | median | max | sum |\n|---|---|---|---|---|\n" + "\n".join(num_rows)
        )
    if cat_rows:
        parts.append("| column | top values (count) |\n|---|---|\n" + "\n".join(cat_rows))
    return "\n\n".join(parts) if parts else "_no numeric or low-cardinality columns_"


def apply_contains(df: object, needle: str) -> object:
    import pandas as pd

    assert isinstance(df, pd.DataFrame)
    q = needle.lower()
    mask = pd.Series(False, index=df.index)
    for col in df.columns:
        try:
            mask = mask | df[col].astype(str).str.lower().str.contains(
                q, na=False, regex=False
            )
        except Exception:  # noqa: BLE001
            continue
    return df.loc[mask]


def apply_where(df: object, expr: str) -> object:
    import pandas as pd

    assert isinstance(df, pd.DataFrame)
    try:
        return df.query(expr, engine="python")
    except Exception as exc:  # noqa: BLE001
        raise TableError(
            f"pandas --where failed ({exc}). "
            "Tip: quote odd column names with backticks, e.g. --where '`Amount` > 10'."
        ) from exc


def frame_to_markdown(df: object, *, max_rows: int, max_cols: int) -> str:
    import pandas as pd

    assert isinstance(df, pd.DataFrame)
    view = df
    notes: list[str] = []
    if max_cols > 0 and view.shape[1] > max_cols:
        view = view.iloc[:, :max_cols]
        notes.append(f"showing first {max_cols} of {df.shape[1]} columns")
    if max_rows > 0 and len(view) > max_rows:
        view = view.head(max_rows)
        notes.append(f"showing first {max_rows} of {len(df)} rows")
    view = view.copy()
    for col in view.columns:
        view[col] = view[col].map(
            lambda v: v
            if not isinstance(v, str)
            else (v if len(v) <= 120 else v[:119] + "…")
        )
    try:
        table = view.to_markdown(index=False)
    except Exception:
        table = view.to_string(index=False)
    if notes:
        return table + "\n\n_" + "; ".join(notes) + "_\n"
    return table + "\n"


def build_table_digest(
    path: Path,
    *,
    sheet: str | None,
    list_sheets: bool,
    no_schema: bool,
    head: int,
    sample: int,
    columns: list[str] | None,
    contains: str | None,
    where: str | None,
    max_cols: int,
    max_read_rows: int | None,
    max_chars: int,
    stats: bool = False,
) -> tuple[str, list[str], list[str], str]:
    notes: list[str] = []
    citations: list[str] = []

    if list_sheets:
        names = list_sheet_names(path)
        body = "## Sheets\n\n" + "\n".join(f"- `{n}`" for n in names) + "\n"
        return body, [f"sheets:{len(names)}"], notes, "pandas"

    all_sheets: list[str] = []
    df, sheet_cite = read_frame(
        path, sheet=sheet, max_read_rows=max_read_rows, sheet_names=all_sheets
    )
    citations.append(sheet_cite)
    import pandas as pd

    assert isinstance(df, pd.DataFrame)
    if max_read_rows is not None:
        notes.append(f"read at most {max_read_rows} rows from disk")

    if columns:
        missing = [c for c in columns if c not in df.columns]
        if missing:
            raise TableError(f"unknown columns: {missing}. Available: {list(df.columns)}")
        df = df.loc[:, columns]
        citations.append("cols:" + ",".join(columns))

    if contains:
        before = len(df)
        df = apply_contains(df, contains)
        notes.append(f"--contains {contains!r}: {before} → {len(df)} rows")
        citations.append(f"contains:{contains}")

    if where:
        before = len(df)
        df = apply_where(df, where)
        notes.append(f"--where: {before} → {len(df)} rows")
        citations.append(f"where:{where}")

    if sample > 0:
        n = min(sample, len(df))
        if n == 0:
            raise TableError("no rows left to sample after filters")
        df = df.sample(n=n, random_state=0)
        notes.append(f"random sample of {n} rows")
        citations.append(f"sample:{n}")

    sections: list[str] = []
    if len(all_sheets) > 1:
        shown = str(all_sheets[sheet] if isinstance(sheet, int) else (sheet or all_sheets[0]))
        names = ", ".join(f"{n} (shown)" if n == shown else n for n in all_sheets)
        sections.append(f"sheets: {names}. Use --sheet NAME for another sheet.")
    if not no_schema:
        sections.append("## Schema\n\n" + schema_markdown(df))
        citations.append("schema")
    if stats:
        sections.append("## Stats\n\n" + stats_markdown(df))
        citations.append("stats")

    # Default head=20 unless user set head=0 and is only sampling / listing schema.
    show_head = head
    if sample > 0 and head == 20:
        # Sample mode: show the sampled frame once, don't also force default head.
        show_head = 0

    if show_head > 0:
        n = min(show_head, len(df))
        total_rows = len(df)
        label = f"{n} of {total_rows} rows" if n < total_rows else f"{n} rows"
        sections.append(
            f"## Head ({label})\n\n"
            + frame_to_markdown(df.head(n), max_rows=n, max_cols=max_cols)
        )
        citations.append(f"head:{n}")
    elif sample > 0:
        sections.append(
            f"## Sample ({len(df)} rows)\n\n"
            + frame_to_markdown(df, max_rows=len(df), max_cols=max_cols)
        )

    if not sections:
        sections.append("## Schema\n\n" + schema_markdown(df))
        citations.append("schema")

    body = "\n\n".join(sections).strip() + "\n"
    if len(body) > max_chars:
        total = len(body)
        body = body[: max_chars - 1] + "…\n"
        notes.append(truncation_note(len(body), total))
    return body, citations, notes, "pandas"


def cmd_table(args: object) -> int:
    path = Path(getattr(args, "path")).expanduser().resolve()
    if not path.is_file():
        print(f"gb table: file not found: {path}", file=sys.stderr)
        return 1

    columns_raw = getattr(args, "columns", None)
    columns = None
    if columns_raw:
        columns = [c.strip() for c in re.split(r"[,]+", columns_raw) if c.strip()]

    max_read_rows = getattr(args, "max_read_rows", None)
    if max_read_rows is not None:
        max_read_rows = int(max_read_rows)

    try:
        body, citations, notes, engine = build_table_digest(
            path,
            sheet=getattr(args, "sheet", None),
            list_sheets=bool(getattr(args, "list_sheets", False)),
            no_schema=bool(getattr(args, "no_schema", False)),
            head=int(getattr(args, "head", 20)),
            sample=int(getattr(args, "sample", 0)),
            columns=columns,
            contains=getattr(args, "contains", None),
            where=getattr(args, "where", None),
            max_cols=int(getattr(args, "max_cols", 20)),
            max_read_rows=max_read_rows,
            max_chars=int(getattr(args, "max_chars", 12_000)),
            stats=bool(getattr(args, "stats", False)),
        )
    except TableError as exc:
        print(f"gb table: {exc}", file=sys.stderr)
        return exc.code
    except Exception as exc:  # noqa: BLE001
        print(f"gb table: failed: {exc}", file=sys.stderr)
        return 1

    out_dir = getattr(args, "out_dir", None)
    result: DigestResult = write_digest(
        source=path,
        body=body,
        engine=engine,
        pages=[],
        citations=citations,
        bytes_in=path.stat().st_size,
        out_dir=Path(out_dir) if out_dir else None,
        query=getattr(args, "contains", None) or getattr(args, "where", None),
        notes=notes,
        preview_chars=int(getattr(args, "preview_chars", 600)),
    )

    if bool(getattr(args, "json", False)):
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(format_human(result))
    if bool(getattr(args, "stdout_full", False)):
        print("\n--- full digest body ---\n")
        print(body)
    return 0
