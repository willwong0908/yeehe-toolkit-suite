"""Translate existing cells in an OOXML copy; preserve unrelated package parts verbatim."""
import json
import sys
from pathlib import Path
from posixpath import join, normpath
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from lxml import etree
from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.utils import column_index_from_string, get_column_letter
from language_scope import explicit, resolve_columns, vacant

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
X = "{%s}" % MAIN


def xml(archive, part):
    return etree.fromstring(archive.read(part), parser=etree.XMLParser(resolve_entities=False, no_network=True))


def serialize(tree):
    return etree.tostring(tree, encoding="UTF-8", xml_declaration=True)


def sheet_part(rel):
    target = rel.get("Target")
    return target.lstrip("/") if target.startswith("/") else normpath(join("xl", target))


def write_translation(row_node, coordinate, column, translation):
    cell = next((c for c in row_node.iterchildren(X+"c") if c.get("r") == coordinate), None)
    if cell is None:
        cell = etree.Element(X+"c", r=coordinate)
        for i, existing in enumerate(row_node):
            if existing.tag != X+"c" or column_index_from_string(existing.get("r").rstrip("0123456789")) > column:
                row_node.insert(i, cell)
                break
        else:
            row_node.append(cell)
    for tag in ("v","is"):
        child = cell.find(X+tag)
        if child is not None:
            cell.remove(child)
    cell.set("t", "inlineStr")
    inline = etree.Element(X+"is")
    cell.insert(0, inline)
    text = etree.SubElement(inline, X+"t")
    text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    text.text = translation


def verify_formula_sources(path, expected):
    # openpyxl exposes either a formula or its cached value. Only books with
    # translated formula sources need this second, streaming view.
    raw = path.open('rb')
    try:
        book = load_workbook(raw, read_only=True, data_only=True)
    except BaseException:
        raw.close()
        raise
    try:
        for sheet, rows in expected.items():
            start = min(rows)
            book[sheet].reset_dimensions()
            values = book[sheet].iter_rows(min_row=start, max_row=max(rows), values_only=True)
            for number, cells in enumerate(values, start):
                for col, text in rows.get(number, {}).items():
                    if col > len(cells) or cells[col-1] is None or str(cells[col-1]) != text:
                        raise ValueError(f"{sheet}!{get_column_letter(col)}{number} 公式原文的计算结果已变更，请重新读取")
    finally:
        book.close()
        raw.close()


def export(source, output, payload):
    expected_hash = payload.get("expectedHash")
    if expected_hash:
        import hashlib
        with source.open("rb") as raw:
            if hashlib.file_digest(raw, "sha256").hexdigest() != expected_hash:
                raise ValueError("源文件已变化，请重新读取附件")
    if Path(payload.get("fileName") or source).suffix.lower() in (".csv", ".tsv", ".psv"):
        from delimited_io import export_delimited
        return export_delimited(source, output, payload)
    expected = payload.get("expected")
    if expected is not None:
        def coordinate(row):
            return (row["sheet"], row["excelRow"], row["targetCol"])

        required = [coordinate(row) for row in expected]
        provided = [coordinate(row) for row in payload["rows"]]
        if len(provided) != len(required) or set(provided) != set(required):
            raise ValueError("译文尚未覆盖本次任务的全部目标格，未生成文件")
    if output.exists() or source.resolve() == output.resolve():
        raise ValueError("输出文件已存在，请另存副本")
    with source.open('rb') as raw:
        book = load_workbook(raw, data_only=False)
    changed, seen, skipped = {}, set(), []
    dimensions = {}
    allowed = {}
    formulas = {}
    scope = payload.get("scope") or {}
    check_source = bool(explicit(scope.get("sourceLanguages")))
    check_target = bool(explicit(scope.get("targetLanguages")))
    try:
        for record in payload["rows"]:
            name, number, src, dst = (record[k] for k in ("sheet","excelRow","sourceCol","targetCol"))
            ws = book[name]
            if name not in dimensions:
                dimensions[name] = (ws.max_row, ws.max_column)
            last_row, last_col = dimensions[name]
            hints = (payload.get("columnHints") or {}).get(name) or {}
            if not hints and any("targets" in v for v in (payload.get("columnHints") or {}).values()):
                raise ValueError("写入范围不包含此工作表")
            layout = "targets" in hints
            start = hints.get("dataStartRow", 2)
            if any(type(i) is not int for i in (number,src,dst)) or not start <= number <= last_row or not 1 <= src <= last_col or not 1 <= dst <= (16384 if layout else last_col) or src == dst:
                raise ValueError("无效的行号、原文列或译文列")
            if hints or check_target or check_source:
                if name not in allowed:
                    header = hints.get("headerRow", 1)
                    if not 0 <= header < start:
                        raise ValueError("表头或正文起始行无效")
                    headers = [ws.cell(header, col).value for col in range(1,last_col+1)] if header else [None]*last_col
                    src_columns, dst_columns, _ = resolve_columns(headers, scope, hints)
                    allowed[name] = set(src_columns), set(dst_columns)
                if (layout or check_target or hints.get("targetCol")) and dst not in allowed[name][1]:
                    raise ValueError(f"{name} 的 {get_column_letter(dst)} 列不属于本轮目标语种或指定译文列")
                if (check_source or (hints or {}).get("sourceCol")) and src not in allowed[name][0]:
                    raise ValueError(f"{name} 的 {get_column_letter(src)} 列不属于本轮原文语种或指定原文列")
            if not layout and not ws.cell(1,dst).value and not hints.get("targetCol"):
                raise ValueError("没有找到译文列表头，请在对话中说明需要填写哪一列")
            target = ws.cell(number,dst)
            address = f"{name}!{target.coordinate}"
            original = record["source"] if "source" in record else record["evidence"]["source"]
            source_cell = ws.cell(number,src)
            if source_cell.data_type == "f":
                row_formulas = formulas.setdefault(name, {}).setdefault(number, {})
                if src in row_formulas and row_formulas[src] != original:
                    raise ValueError(f"{name}!{source_cell.coordinate} 的公式原文不一致")
                row_formulas[src] = original
            if address in seen or (source_cell.data_type != "f" and str(source_cell.value) != original):
                raise ValueError(f"{address} 的原文不符或目标重复，请重新核对")
            seen.add(address)
            if isinstance(target,MergedCell) or (ws.protection.sheet and target.protection.locked):
                raise ValueError(f"{address} 为合并或保护单元格，请核对映射")
            if not vacant(target.value):
                skipped.append(address)
            else:
                value = record["translation"]
                if not isinstance(value,str) or not value.strip() or len(value)>32767:
                    raise ValueError(f"{address} 译文为空或超过 Excel 单元格字数限制")
                changed.setdefault(name,[]).append((number,target.coordinate,dst,value))
        if expected and not changed:
            raise ValueError("待译目标格已全部有内容，本次写入 0 格。请重新扫描文件。")
        if formulas:
            verify_formula_sources(source, formulas)
        with ZipFile(source) as archive:
            workbook = xml(archive,"xl/workbook.xml")
            sheets = workbook.find(X+"sheets")
            rels = xml(archive,"xl/_rels/workbook.xml.rels")
            paths = {r.get("Id"):sheet_part(r) for r in rels}
            updated = {}
            for sheet in sheets:
                edits = changed.get(sheet.get("name"),[])
                if not edits:
                    continue
                part = paths[sheet.get("{%s}id"%REL)]
                tree = xml(archive,part)
                data = tree.find(X+"sheetData")
                rows = {int(r.get("r")):r for r in data.iterchildren(X+"row")}
                for number,coord,col,text in edits:
                    write_translation(rows[number],coord,col,text)
                name = sheet.get("name")
                hints = (payload.get("columnHints") or {}).get(name) or {}
                appended = {col for _,_,col,_ in edits if col > dimensions[name][1]}
                if appended:
                    header = hints.get("headerRow")
                    if header:
                        if header not in rows:
                            raise ValueError("指定的表头行为空，请核对工作表映射")
                        for target in hints["targets"]:
                            col = target["column"]
                            if col in appended:
                                write_translation(rows[header],f"{get_column_letter(col)}{header}",col,target["language"])
                dimension = tree.find(X+"dimension")
                if dimension is not None:
                    # The writable worksheet includes the physical source cells and
                    # every verified destination. Its original XML bounds may be stale.
                    dimension.set("ref", book[name].calculate_dimension())
                updated[part] = serialize(tree)
            with NamedTemporaryFile(dir=output.parent,suffix=".xlsx",delete=False) as tmp:
                staging = Path(tmp.name)
            try:
                with ZipFile(staging,"w") as dest:
                    for item in archive.infolist():
                        if item.filename in updated:
                            dest.writestr(item,updated.pop(item.filename))
                        else:
                            with archive.open(item) as incoming, dest.open(item,"w") as outgoing:
                                copyfileobj(incoming,outgoing,1024*1024)
                staging.rename(output)
            finally:
                staging.unlink(missing_ok=True)
        return dict(written=len(seen)-len(skipped),preserved=skipped)
    finally:
        book.close()


if __name__ == "__main__":
    try:
        print(json.dumps(export(Path(sys.argv[1]),Path(sys.argv[2]),json.load(sys.stdin))))
    except Exception as exc:
        sys.exit(f"无法回填译文：{exc}")
