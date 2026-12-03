"""Build or fill the translation preview workbook. No network, Excel, or bundled xlsx."""
import argparse
import json
import os
from pathlib import Path
from posixpath import normpath, join as join_part
import sys
from io import BytesIO
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

SHEET = "xl/worksheets/sheet1.xml"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"x": MAIN}
ET.register_namespace("x", MAIN)
PKG = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
HEADER_STYLE = "1"
BODY_STYLE = "2"


def inspect_sample(path):
    # The preview expects one small sample sheet. Inspect actual cell values, including
    # shared strings written by Excel and inline strings written by other editors.
    def xml(archive, name):
        if archive.getinfo(name).file_size > 4_000_000:
            raise ValueError("请选择当前样板的模拟 Excel。")
        return ET.fromstring(archive.read(name))

    with ZipFile(path) as archive:
        book = xml(archive, "xl/workbook.xml")
        sheet = book.find("x:sheets/x:sheet", NS)
        if sheet is None:
            raise ValueError("找不到工作表。")
        rid = sheet.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        rels = xml(archive, "xl/_rels/workbook.xml.rels")
        rel = next((r for r in rels if r.get("Id") == rid and r.get("TargetMode") != "External"), None)
        if rel is None:
            raise ValueError("找不到工作表内容。")
        target = rel.get("Target", "")
        part = target.lstrip("/") if target.startswith("/") else normpath(join_part("xl", target))
        sheet_data = xml(archive, part)
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared = ["".join(t.text or "" for t in si.findall(".//x:t", NS))
                      for si in xml(archive, "xl/sharedStrings.xml")]
        records = []
        for row in sheet_data.findall("x:sheetData/x:row", NS):
            n = int(row.get("r"))
            values = [""] * 6
            for c in row.findall("x:c", NS):
                letter = c.get("r", "").removesuffix(str(n))
                if letter not in tuple("ABCDEF"):
                    continue
                v = c.findtext("x:v", default="", namespaces=NS)
                if c.get("t") == "s":
                    v = shared[int(v)]
                elif c.get("t") == "inlineStr":
                    v = "".join(t.text or "" for t in c.findall(".//x:t", NS))
                values[ord(letter) - ord("A")] = v
            if not any(values):
                continue
            if n < 1 or n > 1024:
                raise ValueError("行数超出交互样板范围。")
            while len(records) < n:
                records.append([""] * 6)
            records[n - 1] = values
        return {"sheet": sheet.get("name"), "headers": records[0] if records else [], "rows": records[1:]}


def fill_sheet(sheet_xml, results):
    """The generated sheet has styled, addressable cells in both output columns."""
    root = ET.fromstring(sheet_xml)
    cells = {c.get("r"): c for c in root.findall("x:sheetData/x:row/x:c", NS)}
    if not isinstance(results, list) or not results:
        raise ValueError("请先完成模拟翻译，再导出。")
    addresses = set()
    for result in results:
        row = result["row"]
        col = result["column"]
        if type(row) is not int or row < 2 or col not in ("D", "E"):
            raise ValueError("译文目标超出样板范围。")
        address = f"{col}{row}"
        if address not in cells or address in addresses:
            raise ValueError(f"译文目标不存在或重复：{address}")
        addresses.add(address)
        if result["status"] not in ("translated", "preserved"):
            raise ValueError("未知的译文状态。")
        cell = cells[address]
        if any(cell.find("x:" + k, NS) is not None for k in ("v", "is", "f")):
            continue
        if result["status"] == "preserved":
            raise ValueError("空白目标格无法标记为原有译文。")
        value = result["target"]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"译文为空：{address}")
        cell.set("t", "inlineStr")
        inline = ET.SubElement(cell, f"{{{MAIN}}}is")
        text = ET.SubElement(inline, f"{{{MAIN}}}t")
        text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        text.text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def workbook_spec(payload):
    # Demo copy lives in model.mjs. Callers pass that workbook; this module does not keep a second table.
    book = payload.get("workbook") if isinstance(payload, dict) else None
    if not isinstance(book, dict):
        raise ValueError("缺少样板内容")
    sheet = book.get("sheet")
    columns = book.get("columns")
    rows = book.get("rows")
    if not isinstance(sheet, str) or not sheet.strip() or not isinstance(columns, list) or not columns:
        raise ValueError("缺少样板内容")
    if not isinstance(rows, list) or not rows:
        raise ValueError("缺少样板内容")
    parsed = []
    for column in columns:
        letter = column.get("id") if isinstance(column, dict) else None
        label = column.get("label") if isinstance(column, dict) else None
        if not isinstance(letter, str) or len(letter) != 1 or letter not in tuple("ABCDEF"):
            raise ValueError("样板列无效")
        if not isinstance(label, str):
            raise ValueError("样板列无效")
        parsed.append((letter, label))
    if len({letter for letter, _label in parsed}) != len(parsed):
        raise ValueError("样板列无效")
    table = []
    for item in rows:
        number = item.get("row") if isinstance(item, dict) else None
        cells = item.get("cells") if isinstance(item, dict) else None
        if type(number) is not int or number < 2 or not isinstance(cells, dict):
            raise ValueError("样板行无效")
        values = {}
        for letter, _label in parsed:
            value = cells.get(letter, "")
            if not isinstance(value, str):
                raise ValueError("样板单元格必须是文本")
            values[letter] = value
        table.append((number, values))
    return sheet, parsed, table


def build_sheet(sheet_name, columns, rows):
    root = ET.Element(f"{{{MAIN}}}worksheet")
    ET.SubElement(ET.SubElement(root, f"{{{MAIN}}}sheetPr"), f"{{{MAIN}}}pageSetUpPr", {"fitToPage": "1"})
    ET.SubElement(ET.SubElement(ET.SubElement(root, f"{{{MAIN}}}sheetViews"), f"{{{MAIN}}}sheetView",
                                       {"showGridLines": "0", "workbookViewId": "0"}),
                  f"{{{MAIN}}}pane", {"ySplit": "1", "topLeftCell": "A2", "activePane": "bottomLeft", "state": "frozen"})
    ET.SubElement(root, f"{{{MAIN}}}sheetFormatPr", {"defaultRowHeight": "15"})
    cols = ET.SubElement(root, f"{{{MAIN}}}cols")
    widths = {"A": "14", "B": "12", "C": "42", "D": "40", "E": "40", "F": "24"}
    for index, (letter, _label) in enumerate(columns, start=1):
        ET.SubElement(cols, f"{{{MAIN}}}col", {"min": str(index), "max": str(index), "width": widths.get(letter, "18"),
                                               "customWidth": "1"})
    data = ET.SubElement(root, f"{{{MAIN}}}sheetData")

    def add_row(number, height, style, values):
        row = ET.SubElement(data, f"{{{MAIN}}}row", {"r": str(number), "ht": height, "customHeight": "1"})
        for letter, value in values:
            cell = ET.SubElement(row, f"{{{MAIN}}}c", {"r": f"{letter}{number}", "s": style})
            if value:
                cell.set("t", "str")
                ET.SubElement(cell, f"{{{MAIN}}}v").text = value

    add_row(1, "21", HEADER_STYLE, [(letter, label) for letter, label in columns])
    for number, values in rows:
        add_row(number, "38", BODY_STYLE, [(letter, values[letter]) for letter, _label in columns])
    ET.SubElement(root, f"{{{MAIN}}}pageMargins",
                  {"left": "0.25", "right": "0.25", "top": "0.25", "bottom": "0.25", "header": "0.3", "footer": "0.3"})
    ET.SubElement(root, f"{{{MAIN}}}pageSetup", {"orientation": "landscape", "fitToWidth": "1", "fitToHeight": "0"})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), sheet_name


def styles_xml():
    return """<?xml version="1.0" encoding="UTF-8"?>
<x:styleSheet xmlns:x="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<x:fonts count="3"><x:font><x:sz val="11"/><x:name val="Calibri"/></x:font><x:font><x:sz val="10"/><x:name val="Calibri"/></x:font><x:font><x:b/><x:sz val="10"/><x:name val="Calibri"/></x:font></x:fonts>
<x:fills count="3"><x:fill><x:patternFill patternType="none"/></x:fill><x:fill><x:patternFill patternType="gray125"/></x:fill><x:fill><x:patternFill patternType="solid"><x:fgColor rgb="FFF4F1EA"/></x:patternFill></x:fill></x:fills>
<x:borders count="1"><x:border><x:left/><x:right/><x:top/><x:bottom/><x:diagonal/></x:border></x:borders>
<x:cellStyleXfs count="1"><x:xf numFmtId="0" fontId="0" fillId="0" borderId="0"><x:alignment vertical="center"/></x:xf></x:cellStyleXfs>
<x:cellXfs count="3">
<x:xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<x:xf numFmtId="0" fontId="2" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><x:alignment horizontal="center" vertical="center" wrapText="1"/></x:xf>
<x:xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1"><x:alignment vertical="center" wrapText="1"/></x:xf>
</x:cellXfs>
<x:cellStyles count="1"><x:cellStyle name="Normal" xfId="0"/></x:cellStyles>
</x:styleSheet>
""".encode("utf-8")


def workbook_xml(sheet_name):
    root = ET.Element(f"{{{MAIN}}}workbook")
    ET.SubElement(ET.SubElement(root, f"{{{MAIN}}}sheets"), f"{{{MAIN}}}sheet",
                  {"name": sheet_name, "sheetId": "1", f"{{{OFFICE}}}id": "rId1"})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def package(sheet_xml, sheet_name):
    types = f"""<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="{PKG}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>"""
    root_rels = f"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="{OFFICE}/officeDocument" Target="xl/workbook.xml"/></Relationships>"""
    book_rels = f"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="{OFFICE}/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="{OFFICE}/styles" Target="styles.xml"/></Relationships>"""
    parts = {
        "[Content_Types].xml": types.encode("utf-8"),
        "_rels/.rels": root_rels.encode("utf-8"),
        "xl/workbook.xml": workbook_xml(sheet_name),
        "xl/_rels/workbook.xml.rels": book_rels.encode("utf-8"),
        "xl/styles.xml": styles_xml(),
        SHEET: sheet_xml,
    }
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name in sorted(parts):
            info = ZipInfo(name)
            info.date_time = (1980, 1, 1, 0, 0, 0)
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, parts[name])
    return buffer.getvalue()


def generated_book(payload):
    sheet_name, columns, rows = workbook_spec(payload)
    sheet_xml, _name = build_sheet(sheet_name, columns, rows)
    return package(sheet_xml, sheet_name)


def export_book(payload):
    sheet_name, columns, rows = workbook_spec(payload)
    sheet_xml, _name = build_sheet(sheet_name, columns, rows)
    return package(fill_sheet(sheet_xml, payload.get("results")), sheet_name)


def write_book(path, payload, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    body = generated_book(payload) if mode == "sample" else export_book(payload)
    with NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as staged:
        staging_path = Path(staged.name)
        staged.write(body)
    try:
        os.replace(staging_path, path)
    finally:
        staging_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("sample", "export", "inspect"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.mode == "inspect":
        if not args.input:
            parser.error("inspect requires --input")
        print(json.dumps(inspect_sample(args.input), ensure_ascii=False))
        return
    if not args.output:
        parser.error("sample and export require --output")
    raw = sys.stdin.buffer.read()
    payload = json.loads(raw.decode("utf-8-sig")) if raw.strip() else {}
    write_book(args.output.resolve(), payload, args.mode)


if __name__ == "__main__":
    try:
        main()
    except (BadZipFile, ET.ParseError, IndexError, KeyError, ValueError, OSError, json.JSONDecodeError) as exc:
        sys.exit(str(exc))
