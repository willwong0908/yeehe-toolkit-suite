"""Low-memory helpers for reading modern Excel workbooks.

The helpers in this module deliberately keep the workbook in ``read_only``
mode.  Callers must consume rows as an iterator instead of building a full
worksheet-sized list or DataFrame.
"""

from __future__ import annotations

import codecs
import csv
import io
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


def page(rows, offset=0, limit=20, *, column_offset=None, cell_offset=0, compact=False, cell_chars=256):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("请提供有效的读取位置与行数（1 至 100）")
    if column_offset is not None:
        if any(type(v) is not int or v < 0 for v in (column_offset, cell_offset)) or cell_chars not in (128, 256):
            raise ValueError("列和单元格文本的读取位置须为非负整数")
        result, clipped, chars = [], [], 0
        next_offset = None
        has_more_cols = False
        # A styled, otherwise empty row can have thousands of physical cells.
        # Keep absolute coordinates and bound the work spent looking past blanks.
        scan_limit = max(512, limit) if compact else limit
        # Resume from the iterator position. Row numbers are 1-based for
        # Excel/CSV and 0 for a document or XLIFF header, so number-1 is not
        # a stable next offset.
        position = offset
        for number, row in islice(rows, offset, offset + scan_limit + 1):
            if position >= offset + scan_limit:
                next_offset = position
                break
            if compact:
                width = len(row)
                while width and row[width - 1] in (None, ''):
                    width -= 1
                if not width:
                    position += 1
                    continue
                row = row[:width]
            values = []
            cut = []
            for i, x in enumerate(row[column_offset:column_offset+12], column_offset + 1):
                if not isinstance(x, (int, float, bool)) and x is not None:
                    text = str(x)
                    if len(text) > cell_offset + cell_chars:
                        cut.append([number, i])
                    x = text[cell_offset:cell_offset + cell_chars]
                values.append(x)
            size = sum(len(str(x)) for x in values)
            if len(result) == limit or (result and chars + size > 8192):
                next_offset = position
                break
            chars += size
            has_more_cols |= len(row) > column_offset + 12
            clipped.extend(cut)
            result.append({"row":number, "values":values})
            position += 1
        return {"rows":result, "firstColumn":column_offset+1,
                "nextOffset":next_offset,
                "nextColumnOffset":column_offset+12 if has_more_cols else None,
                **({"clippedCells":clipped, "nextCellOffset":cell_offset+cell_chars} if clipped else {})}
    chunk = list(islice(rows, offset, offset + limit + 1))
    return {"rows": [{"row": n, "values": [x if isinstance(x, (int, float, str, bool)) or x is None else str(x) for x in v]} for n, v in chunk[:limit]],
            "nextOffset": offset + limit if len(chunk) > limit else None}


DELIMITED_EXTENSIONS = frozenset({".csv", ".tsv", ".psv"})


def table_delimiter(text, filename):
    suffix = Path(filename).suffix.lower()
    if suffix == ".tsv":
        return "\t"
    if suffix == ".psv":
        return "|"
    # A pipe in a CSV is normal source text. Only an explicit .psv
    # extension enables pipe splitting; retain legacy CSV dialects.
    candidates_to_try = ",;\t"
    sample = text[:8192]
    try:
        return csv.Sniffer().sniff(sample, delimiters=candidates_to_try).delimiter
    except csv.Error:
        # Sniffer can count an embedded newline as a record boundary. On
        # ambiguity, compare widths of parsed records, including quoted fields.
        candidates = []
        for delimiter in candidates_to_try:
            reader = csv.reader(io.StringIO(sample, newline=""), delimiter=delimiter, strict=True)
            try:
                widths = [len(row) for row in islice(reader, 24) if row]
            except csv.Error:
                continue
            if len(widths) >= 2 and widths[0] > 1 and len(set(widths)) == 1:
                candidates.append(delimiter)
        return candidates[0] if len(candidates) == 1 else ","


@contextmanager
def delimited_table_rows(path, filename):
    with path.open("rb") as stream:
        prefix = stream.read(65536)
    if prefix.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    else:
        try:
            codecs.getincrementaldecoder("utf-8-sig")().decode(prefix)
            encoding = "utf-8-sig"
        except UnicodeDecodeError:
            try:
                from charset_normalizer import from_bytes
                match = from_bytes(prefix).best()
            except (ImportError, ValueError):
                match = None
            if match and match.encoding:
                encoding = match.encoding
            else:
                # Keep the legacy review reader's fallback for non-UTF files.
                # An incomplete final character in the prefix is normal.
                for encoding in ("gb18030", "latin-1"):
                    try:
                        codecs.getincrementaldecoder(encoding)().decode(prefix)
                        break
                    except UnicodeDecodeError:
                        continue
    with path.open(encoding=encoding, newline="") as stream:
        delimiter = table_delimiter(stream.read(8192), filename)
        stream.seek(0)
        yield csv.reader(stream, delimiter=delimiter), encoding, delimiter


@contextmanager
def source_table_rows(path, selected):
    suffix = path.suffix.lower()
    if suffix in DELIMITED_EXTENSIONS:
        sheet = suffix[1:].upper()
        if selected and selected != sheet:
            raise ValueError("找不到指定的工作表")
        with delimited_table_rows(path, path.name) as (rows, _encoding, _delimiter):
            yield [sheet],sheet,enumerate(rows,start=1)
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
