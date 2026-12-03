"""Read physical worksheet coordinates or apply the agent's per-sheet layout."""
import csv
import json
import sys
from contextlib import contextmanager, ExitStack
from itertools import islice
from pathlib import Path

from language_scope import ALIASES, resolve_columns, vacant


@contextmanager
def table(path, sheet, headers_only, bulk_options=None):
    if path.suffix.lower() in ('.xlsx', '.xlsm'):
        from openpyxl import load_workbook
        with ExitStack() as stack:
            book = load_workbook(stack.enter_context(path.open('rb')), read_only=True, data_only=not bulk_options)
            stack.callback(book.close)
            cached_book = None
            def values(ws):
                nonlocal cached_book
                if ws.max_column is None or ws.max_row is None:
                    ws.calculate_dimension(force=True)
                records = ws.iter_rows()
                hints = (bulk_options.get('columnHints') or {}).get(ws.title)
                header = (hints or {}).get('headerRow', 1)
                start = (hints or {}).get('dataStartRow', header + 1)
                if not 0 <= header < start or start > (ws.max_row or 1) + 1:
                    raise ValueError(f'{ws.title} 的表头或正文起始行超出范围')
                headers = (None,) * (ws.max_column or 1)
                for number in range(1, start):
                    cells = next(records, ())
                    if number == header:
                        headers = tuple(cell.value for cell in cells)
                        headers += (None,) * max(0, (ws.max_column or 0) - len(headers))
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
                            cached_rows = cached_book[ws.title].iter_rows(values_only=True)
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
            yield [(s.title, values(s) if bulk_options else s.iter_rows(values_only=True)) for s in sheets]
    elif path.suffix.lower() in ('.csv', '.tsv'):
        with path.open('rb') as stream:
            prefix = stream.read(4)
        encoding = 'utf-16' if prefix.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
        with path.open(encoding=encoding, newline='') as stream:
            yield [('table', csv.reader(stream, delimiter='\t' if path.suffix.lower()=='.tsv' else ','))]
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
    with table(path, options.get('sheet'), physical or headers_only or bool(scoped), options if scoped else None) as sheets:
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
            result.append(dict(name=name, headers=headers, firstDataRow=offset+2, rows=rows))
    return result


if __name__ == '__main__':
    try:
        print(json.dumps(inspect(Path(sys.argv[1]), json.load(sys.stdin)), default=str))
    except Exception as exc:
        sys.exit(f'无法读取表格：{exc}')
