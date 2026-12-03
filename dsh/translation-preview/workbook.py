"""Copy or fill the bundled translation preview workbook. No network or Excel install required."""
import argparse
import json
import os
from pathlib import Path
from posixpath import normpath, join as join_part
import shutil
import sys
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

SAMPLE = Path(__file__).with_name("雾港灯会.xlsx")
SHEET = "xl/worksheets/sheet1.xml"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"x": MAIN}
ET.register_namespace("x", MAIN)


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
    """The bundled sheet has styled, addressable cells in both output columns."""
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


def export(output, payload):
    # Replace only the worksheet. Existing values, row heights, styles and other ZIP parts survive.
    with ZipFile(SAMPLE) as source:
        sheet = fill_sheet(source.read(SHEET), payload["results"])
        with ZipFile(output, "w") as dest:
            for info in source.infolist():
                dest.writestr(info, sheet if info.filename == SHEET else source.read(info))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("sample", "export", "inspect"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.mode == "inspect":
        if not args.input:
            parser.error("inspect requires --input")
        print(json.dumps(inspect_sample(args.input)))
        return
    if not args.output:
        parser.error("sample and export require --output")
    output = args.output.resolve()
    if output == SAMPLE.resolve():
        if args.mode == "sample":
            return
        raise ValueError("请另选输出位置，以保留原始模拟文件。")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Write only complete archives to the chosen destination.
    with NamedTemporaryFile(dir=output.parent, suffix=".xlsx", delete=False) as staged:
        staging_path = Path(staged.name)
    try:
        if args.mode == "sample":
            shutil.copyfile(SAMPLE, staging_path)
        else:
            export(staging_path, json.loads(sys.stdin.buffer.read().decode("utf-8-sig")))
        os.replace(staging_path, output)
    finally:
        staging_path.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except (BadZipFile, ET.ParseError, IndexError, KeyError, ValueError, OSError) as exc:
        sys.exit(str(exc))
