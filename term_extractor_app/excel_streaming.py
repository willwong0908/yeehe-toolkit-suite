"""Low-memory helpers for reading modern Excel workbooks.

The helpers in this module deliberately keep the workbook in ``read_only``
mode.  Callers must consume rows as an iterator instead of building a full
worksheet-sized list or DataFrame.
"""

from __future__ import annotations

import csv
from itertools import chain, islice
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator, Sequence

from openpyxl import load_workbook


STREAMABLE_EXTENSIONS = {".xlsx", ".xlsm"}


def is_streamable_excel(path: str | Path) -> bool:
    return Path(path).suffix.lower() in STREAMABLE_EXTENSIONS


@contextmanager
def open_streaming_workbook(
    path: str | Path | BinaryIO,
    *,
    data_only: bool = True,
    extension_hint: str | None = None,
):
    """Open an xlsx/xlsm workbook without expanding all cells into memory."""
    suffix = (extension_hint or "").lower()
    if not suffix:
        suffix = Path(path).suffix.lower() if isinstance(path, (str, Path)) else ""
    workbook = load_workbook(path, read_only=True, data_only=data_only, keep_vba=suffix == ".xlsm")
    try:
        for worksheet in workbook.worksheets:
            # Some exported files have a stale ``dimension`` value.  Reset it
            # before iteration so read-only mode discovers actual populated
            # cells instead of silently truncating columns.
            try:
                worksheet.reset_dimensions()
            except (AttributeError, ValueError):
                pass
        yield workbook
    finally:
        workbook.close()


def cell_text(value: object) -> str:
    if value is None:
        return ""
    return str(value)


def header_map_from_values(values: Sequence[object]) -> dict[str, int]:
    """Map non-empty headers to their leftmost zero-based column index."""
    headers: dict[str, int] = {}
    for index, value in enumerate(values):
        name = cell_text(value).strip()
        if name and name not in headers:
            headers[name] = index
    return headers


def iter_sheet_rows(worksheet, *, min_row: int = 1, max_col: int | None = None, values_only: bool = True) -> Iterator[tuple[int, tuple[object, ...]]]:
    """Yield sheet rows with their one-based row numbers."""
    options = {"min_row": min_row, "values_only": values_only}
    if max_col is not None:
        options["max_col"] = max_col
    for row_number, row in enumerate(worksheet.iter_rows(**options), start=min_row):
        yield row_number, tuple(row)


def data_rows(rows, header_row, data_start):
    """Split numbered physical records, leaving the first data record in the stream."""
    if type(header_row) is not int or type(data_start) is not int or not 0 <= header_row < data_start <= 1048576:
        raise ValueError("请核对表头行和正文起始行，无表头时表头行为 0")
    header = ()
    for number, values in rows:
        if number >= data_start:
            return header, chain(((number, values),), rows)
        if number == header_row:
            header = values
    return header, iter(())


def page(rows, offset=0, limit=20, *, column_offset=None, cell_offset=0):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("请提供有效的读取位置与行数（1 至 100）")
    if column_offset is not None:
        if any(type(v) is not int or v < 0 for v in (column_offset, cell_offset)):
            raise ValueError("列和单元格文本的读取位置须为非负整数")
        result, clipped, chars = [], [], 0
        has_more_rows = has_more_cols = False
        for number, row in islice(rows, offset, offset + limit + 1):
            values = []
            cut = []
            for i, x in enumerate(row[column_offset:column_offset+12], column_offset + 1):
                if not isinstance(x, (int, float, bool)) and x is not None:
                    text = str(x)
                    if len(text) > cell_offset + 256:
                        cut.append([number, i])
                    x = text[cell_offset:cell_offset + 256]
                values.append(x)
            size = sum(len(str(x)) for x in values)
            if len(result) == limit or (result and chars + size > 8192):
                has_more_rows = True
                break
            chars += size
            has_more_cols |= len(row) > column_offset + 12
            clipped.extend(cut)
            result.append({"row":number, "values":values})
        return {"rows":result, "firstColumn":column_offset+1,
                "nextOffset":offset+len(result) if has_more_rows else None,
                "nextColumnOffset":column_offset+12 if has_more_cols else None,
                **({"clippedCells":clipped, "nextCellOffset":cell_offset+256} if clipped else {})}
    chunk = list(islice(rows, offset, offset + limit + 1))
    return {"rows": [{"row": n, "values": [x if isinstance(x, (int, float, str, bool)) or x is None else str(x) for x in v]} for n, v in chunk[:limit]],
            "nextOffset": offset + limit if len(chunk) > limit else None}


@contextmanager
def source_table_rows(path, selected):
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        sheet = suffix[1:].upper()
        if selected and selected != sheet:
            raise ValueError("找不到指定的工作表")
        with path.open("rb") as binary:
            prefix = binary.read(65536)
        if prefix.startswith((b"\xff\xfe",b"\xfe\xff")):
            encoding = "utf-16"
        else:
            import codecs
            try:
                codecs.getincrementaldecoder("utf-8-sig")().decode(prefix, final=False)
                encoding = "utf-8-sig"
            except UnicodeDecodeError:
                encoding = "gb18030"
        with path.open(encoding=encoding,newline="") as stream:
            yield [sheet],sheet,enumerate(csv.reader(stream, delimiter="\t" if suffix == ".tsv" else ","),start=1)
        return
    if suffix == ".xls":
        from term_extractor_app.ai_review.excel_compat import open_review_workbook
        reader = open_review_workbook
    else:
        reader = open_streaming_workbook
    with reader(path) as workbook:
        by_name = {sheet.title:sheet for sheet in workbook.worksheets}
        if not by_name:
            raise ValueError("工作簿没有工作表")
        sheet = selected or next(iter(by_name))
        if sheet not in by_name:
            raise ValueError("找不到指定的工作表")
        yield list(by_name),sheet,iter_sheet_rows(by_name[sheet])
