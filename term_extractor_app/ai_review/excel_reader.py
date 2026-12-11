from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl.utils import get_column_letter

from .excel_compat import open_review_workbook


def _cell_to_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _normalize_layout(header_row: int | None, data_start_row: int | None) -> tuple[int, int]:
    """把外部传入的表头行/正文起始行归一化为 openpyxl 的 1 基行号。

    缺省回落到 1 / 2，与历史行为完全一致；无表头场景约定 header_row=0。
    """
    for name, value in (("表头行号", header_row), ("正文起始行号", data_start_row)):
        if value is not None and type(value) is not int:
            raise ValueError(f"{name}必须是整数")
    header = header_row if header_row is not None else 1
    data_start = data_start_row if data_start_row is not None else header + 1
    if header < 0:
        raise ValueError("表头行号不能为负数（无表头请传 0）")
    if header and data_start <= header:
        raise ValueError("正文起始行必须在表头行之后")
    if data_start < 1:
        raise ValueError("正文起始行号至少为 1")
    return header, data_start


def _sheet_columns(sheet: Any, header_row: int = 1, data_start_row: int = 2) -> list[dict[str, Any]]:
    if header_row:
        header_cells = next(
            sheet.iter_rows(min_row=header_row, max_row=header_row, values_only=True), None
        )
        headers = [_cell_to_text(value) for value in header_cells] if header_cells else []
    else:
        headers = []
    used_indexes: set[int] = {index for index, header in enumerate(headers) if header}

    for row in sheet.iter_rows(min_row=data_start_row, values_only=True):
        for index, value in enumerate(row):
            if _cell_to_text(value):
                used_indexes.add(index)

    return [
        {
            "index": index,
            "letter": get_column_letter(index + 1),
            "header": headers[index] if index < len(headers) else "",
        }
        for index in sorted(used_indexes)
    ]


def read_excel_headers(
    path: Path,
    header_row: int | None = None,
    data_start_row: int | None = None,
) -> dict[str, Any]:
    layout = _normalize_layout(header_row, data_start_row)
    try:
        with open_review_workbook(path) as workbook:
            return _read_headers_from_workbook(workbook, layout)
    except Exception:
        # A small number of malformed exports cannot be traversed in read-only
        # mode.  Preserve the old compatibility path for those files only.
        workbook = open_review_workbook(path, read_only=False)
        try:
            return _read_headers_from_workbook(workbook, layout)
        finally:
            workbook.close()


def _read_headers_from_workbook(
    workbook: Any, layout: tuple[int, int] = (1, 2)
) -> dict[str, Any]:
    headers_by_sheet: dict[str, list[str]] = {}
    columns_by_sheet: dict[str, list[dict[str, Any]]] = {}
    ordered_headers: list[str] = []
    seen: set[str] = set()

    for sheet in workbook.worksheets:
        columns = _sheet_columns(sheet, layout[0], layout[1])
        columns_by_sheet[sheet.title] = columns
        headers = [column["header"] for column in columns if column["header"]]
        headers_by_sheet[sheet.title] = headers
        for header in headers:
            if header not in seen:
                seen.add(header)
                ordered_headers.append(header)

    if not any(columns_by_sheet.values()):
        raise ValueError("没有读取到可用列，请确认 Excel 中存在非空列")

    return {
        "headers": ordered_headers,
        "headers_by_sheet": headers_by_sheet,
        "columns_by_sheet": columns_by_sheet,
        "sheet_names": list(headers_by_sheet.keys()),
        "header_row": layout[0],
        "data_start_row": layout[1],
    }


def read_excel_items(
    path: Path,
    source_column: str,
    target_column: str,
    source_file: str,
    header_row: int | None = None,
    data_start_row: int | None = None,
) -> list[dict[str, Any]]:
    header_line, data_start = _normalize_layout(header_row, data_start_row)
    if not header_line:
        raise ValueError("无表头时请按列位置配置原文和译文")
    with open_review_workbook(path) as workbook:
        items: list[dict[str, Any]] = []
        order = 0

        for sheet in workbook.worksheets:
            header_cells = next(
                sheet.iter_rows(min_row=header_line, max_row=header_line, values_only=True), None
            )
            headers = [_cell_to_text(value) for value in header_cells] if header_cells else []
            if source_column not in headers or target_column not in headers:
                continue

            source_index = headers.index(source_column)
            target_index = headers.index(target_column)

            for row_number, row in enumerate(
                sheet.iter_rows(min_row=data_start, values_only=True), start=data_start
            ):
                source_text = _cell_to_text(row[source_index]) if source_index < len(row) else ""
                target_text = _cell_to_text(row[target_index]) if target_index < len(row) else ""
                if not source_text and not target_text:
                    continue

                status_note = ""
                if not source_text:
                    status_note = "原文为空"
                elif not target_text:
                    status_note = "译文为空"

                order += 1
                items.append(
                    {
                        "source_file": source_file,
                        "sheet_name": sheet.title,
                        "segment_id": None,
                        "row_number": row_number,
                        "source_text": source_text,
                        "target_text": target_text,
                        "status_note": status_note,
                        "item_order": order,
                        "info": [],
                        "source_column": get_column_letter(source_index + 1),
                        "target_column": get_column_letter(target_index + 1),
                    }
                )

    if not items:
        raise ValueError("没有读取到可审校条目，请检查原文列和译文列是否选择正确")
    return items


def read_excel_items_by_mapping(path: Path, mapping: dict[str, Any], source_file: str) -> list[dict[str, Any]]:
    validate_excel_mapping(mapping)
    # 整簿默认布局，可被每个 sheet_config 的 header_row/data_start_row 覆盖；缺省维持 1/2。
    default_header, default_data_start = _normalize_layout(
        mapping.get("header_row"), mapping.get("data_start_row")
    )
    with open_review_workbook(path) as workbook:
        sheet_map = {sheet.title: sheet for sheet in workbook.worksheets}
        items: list[dict[str, Any]] = []
        order = 0

        for sheet_config in mapping.get("sheets", []):
            sheet_name = str(sheet_config.get("sheet_name") or "")
            sheet = sheet_map.get(sheet_name)
            if sheet is None:
                continue

            mappings = sheet_config.get("mappings", [])
            if not isinstance(mappings, list):
                continue

            sheet_header = sheet_config.get("header_row")
            sheet_data_start = sheet_config.get("data_start_row")
            if sheet_header is None:
                sheet_header = default_header
                if sheet_data_start is None:
                    sheet_data_start = default_data_start
            # A sheet with its own header derives its own body start unless it
            # also specifies one. Never apply another sheet's absolute offset.
            _, data_start = _normalize_layout(sheet_header, sheet_data_start)

            for column_mapping in mappings:
                source_index = _as_column_index(column_mapping.get("source_column"))
                target_index = _as_column_index(column_mapping.get("target_column"))
                if source_index is None or target_index is None:
                    continue

                info_columns = _normalize_info_columns(column_mapping.get("info_columns", []))
                source_label = get_column_letter(source_index + 1)
                target_label = get_column_letter(target_index + 1)
                max_column = max(
                    [source_index, target_index, *[info_column["column"] for info_column in info_columns]]
                ) + 1

                for row_number, row in enumerate(
                    sheet.iter_rows(min_row=data_start, max_col=max_column, values_only=True),
                    start=data_start,
                ):
                    source_text = _cell_to_text(row[source_index]) if source_index < len(row) else ""
                    target_text = _cell_to_text(row[target_index]) if target_index < len(row) else ""
                    if not source_text and not target_text:
                        continue

                    info_items = []
                    for info_column in info_columns:
                        index = info_column["column"]
                        value = _cell_to_text(row[index]) if index < len(row) else ""
                        if value:
                            info_items.append(
                                {
                                    "category": info_column.get("category", ""),
                                    "value": value,
                                    "column": get_column_letter(index + 1),
                                }
                            )

                    status_note = ""
                    if not source_text:
                        status_note = "原文为空"
                    elif not target_text:
                        status_note = "译文为空"

                    order += 1
                    items.append(
                        {
                            "source_file": source_file,
                            "sheet_name": sheet.title,
                            "segment_id": None,
                            "row_number": row_number,
                            "source_text": source_text,
                            "target_text": target_text,
                            "status_note": status_note,
                            "item_order": order,
                            "info": info_items,
                            "location": {"source_language": column_mapping.get("source_language") or mapping.get("source_language") or "auto", "target_language": column_mapping.get("target_language") or mapping.get("target_language") or "auto"},
                            "source_column": source_label,
                            "target_column": target_label,
                        }
                    )

    if not items:
        raise ValueError("没有读取到可审校条目，请检查列映射是否正确")
    return items


def validate_excel_mapping(mapping: dict[str, Any]) -> None:
    total_mappings = 0
    for sheet_config in mapping.get("sheets", []):
        sheet_name = str(sheet_config.get("sheet_name") or "")
        mappings = sheet_config.get("mappings", [])
        if not sheet_name or not isinstance(mappings, list):
            continue
        source_columns: set[int] = set()
        target_columns: set[int] = set()
        for column_mapping in mappings:
            source_index = _as_column_index(column_mapping.get("source_column"))
            target_index = _as_column_index(column_mapping.get("target_column"))
            if source_index is None:
                raise ValueError(f"{sheet_name} 存在未选择原文列的配置")
            if target_index is None:
                raise ValueError(f"{sheet_name} 的 {get_column_letter(source_index + 1)} 列缺少译文列")
            if target_index in target_columns:
                raise ValueError(f"{sheet_name} 的 {get_column_letter(target_index + 1)} 列被多个原文列共用为译文列")
            if source_index == target_index:
                raise ValueError(f"{sheet_name} 的原文列和译文列不能相同")
            for info_column in _normalize_info_columns(column_mapping.get("info_columns", [])):
                info_index = info_column["column"]
                if info_index == target_index:
                    raise ValueError(f"{sheet_name} 的 {get_column_letter(info_index + 1)} 列不能同时作为译文列和信息列")
                if info_index == source_index:
                    raise ValueError(f"{sheet_name} 的 {get_column_letter(info_index + 1)} 列不能同时作为原文列和信息列")
            source_columns.add(source_index)
            target_columns.add(target_index)
            total_mappings += 1

    if total_mappings == 0:
        raise ValueError("请至少配置一组原文列和译文列")


def _as_column_index(value: Any) -> int | None:
    try:
        index = int(value)
    except (TypeError, ValueError):
        return None
    return index if index >= 0 else None


def _normalize_info_columns(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    normalized = []
    for item in value:
        if not isinstance(item, dict):
            continue
        index = _as_column_index(item.get("column"))
        if index is not None:
            normalized.append({"column": index, "category": str(item.get("category") or "").strip()})
    return normalized

