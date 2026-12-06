"""Read an export file into rows of {column: cell}. CSV in UTF-8 (with or without a byte-order mark) or Windows-1252;
XLSX with the header on any row. Cells keep their types from spreadsheets (numbers, datetimes)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from carryover.config import ConfigError, EntitySpec, suggest


@dataclass
class Table:
    path: Path
    columns: list[str]
    rows: list[tuple[str, dict[str, Any]]]  # (source id, cells)


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Excel on Windows saves "CSV" as Windows-1252.
        return data.decode("cp1252")


def _csv(path: Path) -> tuple[list[str], Iterator[tuple[int, list[Any]]]]:
    reader = csv.reader(io.StringIO(_decode(path.read_bytes()), newline=""))
    header = next(reader, None)
    if header is None:
        raise ConfigError(f"{path} is empty")
    return [h.strip() for h in header], ((i + 2, r) for i, r in enumerate(reader))


def _xlsx(path: Path, sheet: str | None, header_row: int) -> tuple[list[str], Iterator[tuple[int, list[Any]]]]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    if sheet is not None and sheet not in wb.sheetnames:
        raise ConfigError(
            f"{path.name} has no sheet '{sheet}'.{suggest(sheet, wb.sheetnames)} Sheets: {', '.join(wb.sheetnames)}."
        )
    ws = wb[sheet] if sheet else wb.worksheets[0]
    rows = ws.iter_rows(min_row=header_row, values_only=True)
    header = next(rows, None)
    if header is None:
        raise ConfigError(f"{path.name}: nothing on row {header_row}")
    return [str(h).strip() if h is not None else "" for h in header], (
        (header_row + 1 + i, list(r)) for i, r in enumerate(rows)
    )


def read(data_dir: Path, spec: EntitySpec, where: str) -> Table:
    path = data_dir / spec.file
    if not path.exists():
        raise ConfigError(f"{where}.file: {path} does not exist")
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        columns, raw = _xlsx(path, spec.sheet, spec.header_row)
    else:
        columns, raw = _csv(path)

    wanted = [c for f in spec.fields.values() for c in f.columns] + [lk.from_ for lk in spec.links.values()]
    if spec.id != "row":
        wanted.append(spec.id)
    for col in wanted:
        if col not in columns:
            raise ConfigError(
                f"{where}: {path.name} has no column '{col}'.{suggest(col, columns)} "
                f"Columns: {', '.join(c for c in columns if c)}."
            )

    rows: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    for line, cells in raw:
        if all(c is None or (isinstance(c, str) and not c.strip()) for c in cells):
            continue
        row = {columns[i]: cells[i] if i < len(cells) else None for i in range(len(columns)) if columns[i]}
        rid = f"row {line}" if spec.id == "row" else str(row.get(spec.id) or "").strip()
        if not rid:
            rid = f"row {line}"  # no id: still a row, keyed by where it sits, so it can be rejected by name
        if rid in seen:
            raise ConfigError(f"{where}: id '{rid}' appears twice in {path.name}; '{spec.id}' must be unique")
        seen.add(rid)
        rows.append((rid, row))
    return Table(path=path, columns=columns, rows=rows)
