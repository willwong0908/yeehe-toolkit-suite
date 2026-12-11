"""Read physical worksheet coordinates or apply the agent's per-sheet layout."""
import json
import sys
from contextlib import contextmanager, ExitStack
from itertools import islice
from pathlib import Path

from delimited_io import read_delimited
from language_scope import ALIASES, resolve_columns, vacant


@contextmanager
def table(path, sheet, headers_only, bulk_options=None, filename=None):
    suffix = Path(filename or path).suffix.lower()
    if suffix in ('.xlsx', '.xlsm'):
        from openpyxl import load_workbook
        with ExitStack() as stack:
            book = load_workbook(stack.enter_context(path.open('rb')), read_only=True, data_only=not bulk_options)
            stack.callback(book.close)
            cached_book = None
            def values(ws):
                nonlocal cached_book
                # Some producers save a dimension of A1 even when sheetData has more
                # rows and columns. Stream the actual cells, including for previews.
                ws.reset_dimensions()
                if not bulk_options:
                    yield from ws.iter_rows(values_only=True)
                    return
                records = ws.iter_rows()
                hints = (bulk_options.get('columnHints') or {}).get(ws.title)
                header = (hints or {}).get('headerRow', 1)
                start = (hints or {}).get('dataStartRow', header + 1)
                if not 0 <= header < start:
                    raise ValueError(f'{ws.title} 的表头或正文起始行超出范围')
                headers = ()
                for number in range(1, start):
                    cells = next(records, None)
                    if cells is None and number > 1:
                        raise ValueError(f'{ws.title} 的表头或正文起始行超出范围')
                    if number == header:
                        headers = tuple(cell.value for cell in cells or ())
                # A mapping can use columns whose headers are blank (or no header
                # at all). Inspect their physical width only when it is needed.
                if hints:
                    needed = max(hints.get('sourceCol') or 0, hints.get('targetCol') or 0,
                                 *hints.get('contextCols', []),
                                 *(target['column'] - 1 for target in hints.get('targets', [])))
                    if needed > len(headers):
                        width = len(headers)
                        for row in ws.iter_rows(values_only=True):
                            width = max(width, len(row))
                            if width >= needed:
                                break
                        headers += (None,) * max(0, width - len(headers))
                yield headers
                sources, targets, _ = resolve_columns(headers, bulk_options['scope'], hints)
                cached_rows, cached_number = None, 0
                for number, cells in enumerate(records, start):
                    row = [cell.value for cell in cells]
                    # Keep target formulas occupied even when they have no cached result.
                    # Original text computed by a formula uses Excel's saved result.
                    formulas = [i-1 for i in sources if i <= len(cells) and cells[i-1].data_type == 'f']
                    has_empty_target = any(i > len(row) or vacant(row[i-1]) for i in targets)
                    if formulas and has_empty_target and number >= (bulk_options.get('firstRow') or start):
                        if cached_rows is None:
                            if cached_book is None:
                                cached_book = load_workbook(stack.enter_context(path.open('rb')), read_only=True, data_only=True)
                                stack.callback(cached_book.close)
                            cached_sheet = cached_book[ws.title]
                            cached_sheet.reset_dimensions()
                            cached_rows = cached_sheet.iter_rows(values_only=True)
                        cached = next(islice(cached_rows, number-cached_number-1, None), ())
                        cached_number = number
                        for i in formulas:
                            if i >= len(cached) or cached[i] is None:
                                raise ValueError(f'{ws.title} 第 {number} 行原文为公式，缺少计算结果，请在 Excel 中重算并保存')
                            row[i] = cached[i]
                    yield row
            sheets = [book[sheet]] if sheet else book.worksheets if headers_only else book.worksheets[:1]
            if bulk_options and bulk_options.get('mappedSheets'):
                names = bulk_options['columnHints']
                if not names.keys() <= {ws.title for ws in sheets}:
                    raise ValueError('指定的工作表不存在于当前范围')
                sheets = [ws for ws in sheets if ws.title in names]
            yield [(s.title, values(s)) for s in sheets]
    elif suffix in ('.csv', '.tsv', '.psv'):
        if sheet and sheet != 'table':
            raise ValueError('文本表格应选择 table')
        records, _, _, _ = read_delimited(path, filename or path)
        if bulk_options:
            hints = (bulk_options.get('columnHints') or {}).get('table')
            if not hints:
                raise ValueError('缺少 table 的原译列映射')
            header, start = hints['headerRow'], hints['dataStartRow']
            if not 0 <= header < start <= len(records)+1:
                raise ValueError('表头或正文起始行超出记录范围')
            width = max((len(row) for row, _ in records), default=0)
            labels = list(records[header-1][0]) if header else []
            labels.extend([''] * (width-len(labels)))
            from itertools import chain
            rows = chain([labels], (row for row, _ in islice(records, start-1, None)))
        else:
            rows = (row for row, _ in records)
        yield [('table', rows)]
    else:
        raise ValueError('此格式请使用原生文件读取工具。')


def inspect(path, options):
    headers_only = options.get('headersOnly', False)
    offset = max(0, int(options.get('offset', 0)))
    limit = min(100, max(1, int(options.get('limit', 8))))
    result = []
    scoped = options.get('scope')
    bulk = bool(scoped and options.get('bulk'))
    remaining = limit
    physical = options.get('physical', False)
    with table(path, options.get('sheet'), physical or headers_only or bool(scoped), options if scoped else None, options.get('fileName')) as sheets:
        if physical and options.get("paged"):
            # Only materialize one sheet. The other names are an index into it.
            sheet_offset = 0 if options.get("sheet") else max(0, int(options.get("sheetOffset") or 0))
            column = max(0, int(options.get("columnOffset") or 0))
            text_offset = max(0, int(options.get("cellOffset") or 0))
            limit = min(limit, 16)
            page = sheets[sheet_offset:sheet_offset+40]
            for idx, (name, records) in enumerate(page):
                if idx:
                    result.append({"name":name, "selectBy":"sheet"})
                    continue
                selected = list(islice(records, offset, offset + limit + 1))
                rows, clipped = [], []
                more_columns = False
                for number, record in enumerate(selected[:limit], offset + 1):
                    row = []
                    more_columns |= len(record) > column + 12
                    for col, value in enumerate(record[column:column+12], column + 1):
                        if isinstance(value, str):
                            if len(value) > text_offset + 128:
                                clipped.append([number, col])
                            value = value[text_offset:text_offset+128]
                        row.append(value)
                    rows.append(row)
                result.append({"name":name, "firstRow":offset+1,"firstColumn":column+1,"rows":rows,
                    "nextOffset":offset+limit if len(selected)>limit else None,
                    "nextColumnOffset":column+12 if more_columns else None,
                    **({"clippedCells":clipped, "nextCellOffset":text_offset+128} if clipped else {}),
                    **({"nextSheetOffset":sheet_offset+40} if sheet_offset+40<len(sheets) else {})})
            return result
        for name, records in sheets:
            if physical:
                rows = list(islice(records, offset, offset + limit + 1))
                result.append(dict(name=name, firstRow=offset+1, rows=rows[:limit],
                                   nextOffset=offset+limit if len(rows)>limit else None))
                continue
            headers = next(records, ())
            if scoped:
                hints = (options.get('columnHints') or {}).get(name)
                start = (hints or {}).get('dataStartRow', 2)
                sources, targets, codes = resolve_columns(headers, scoped, hints)
                entry = dict(name=name, headers=headers, sourceColumns=sources, targetColumns=targets, pending=[])
                if bulk:
                    entry["languages"] = codes if hints and "targets" in hints else [code if code in ALIASES.values() else "" for code in codes]
                result.append(entry)
                if not sources or not targets:
                    continue
                if not bulk and remaining <= 0:
                    entry["nextOffset"] = offset
                    continue
                # Offsets count physical data rows, including rows with no missing translation.
                # Never omit a partial row when the return limit is reached.
                begin = max(offset, (options.get('firstRow') or start)-start) if bulk else offset
                stop = options.get('lastRow') if bulk else offset + 512 + start
                for index, row in enumerate(islice(records, begin, max(0,stop-start+1) if stop is not None else None), begin):
                    if not bulk and (index == offset + 512 or len(entry["pending"]) >= remaining):
                        entry["nextOffset"] = index
                        break
                    for dst in targets:
                        if dst <= len(row) and not vacant(row[dst-1]):
                            continue
                        available = [i for i in sources if i <= len(row) and not vacant(row[i-1])]
                        if not available:
                            continue
                        item = dict(excelRow=index+start, targetCol=dst)
                        if len(available) == 1:
                            item.update(sourceCol=available[0], source=row[available[0]-1])
                        else:
                            item["sources"] = {i:row[i-1] for i in available}
                        context = {
                            str(i):v for i, v in enumerate(row, 1) if i <= len(headers) and
                            v not in (None, "") and i not in sources and i not in targets and
                            (i in hints.get("contextCols", []) if hints and "targets" in hints else str(headers[i-1]).strip().lower() in
                             {"context", "description", "备注", "说明", "上下文", "type", "key", "id", "speaker"})
                        }
                        if context:
                            item["context"] = context
                        entry["pending"].append(item)
                remaining -= len(entry["pending"])
                continue
            rows = [] if headers_only else list(islice(records, offset, offset + limit))
            if isinstance(headers, tuple):
                rows = [row + (None,) * max(0, len(headers) - len(row)) for row in rows]
            result.append(dict(name=name, headers=headers, firstDataRow=offset+2, rows=rows))
    return result


if __name__ == '__main__':
    try:
        print(json.dumps(inspect(Path(sys.argv[1]), json.load(sys.stdin)), default=str))
    except Exception as exc:
        sys.exit(f'无法读取表格：{exc}')
