"""Read and fill delimited records using the physical mapping chosen for this file."""
import codecs
import csv
import io
import os
import re
import sys
import tempfile
from pathlib import Path

from openpyxl.utils import get_column_letter
from language_scope import resolve_columns, vacant

if Path(__file__).with_name("excel_streaming.py").is_file():
    from excel_streaming import sniff_delimiter
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from term_extractor_app.excel_streaming import sniff_delimiter


def read_delimited(path, filename):
    raw = path.read_bytes()
    bom, encoding = b"", "utf-8"
    for mark, codec in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_BE, "utf-16-be"), (codecs.BOM_UTF16_LE, "utf-16-le")):
        if raw.startswith(mark):
            bom, encoding = mark, codec
            break
    try:
        text = raw[len(bom):].decode(encoding)
    except UnicodeDecodeError:
        if bom:
            raise
        encoding = "gb18030"
        text = raw.decode(encoding)
    if "\x00" in text:
        raise ValueError("文本表格编码不明确，请以 UTF-8 或带 BOM 的 UTF-16 保存")
    delimiter = "\t" if Path(filename).suffix.lower() == ".tsv" else sniff_delimiter(text)
    stream = io.StringIO(text, newline="")
    reader = csv.reader(stream, delimiter=delimiter, strict=True)
    records = []
    start = 0
    for values in reader:
        end = stream.tell()
        records.append((values, text[start:end]))
        start = end
    return records, encoding, bom, delimiter


def export_delimited(source, output, payload):
    records, encoding, bom, delimiter = read_delimited(source, payload["fileName"])
    hints = (payload.get("columnHints") or {}).get("table")
    if not hints or "targets" not in hints:
        raise ValueError("请指定 table 的原译列、表头和正文起始行")
    header, first = hints["headerRow"], hints["dataStartRow"]
    if not 0 <= header < first <= len(records) + 1:
        raise ValueError("表格映射超出记录范围")
    width = max((len(values) for values, _ in records), default=0)
    labels = list(records[header-1][0]) if header else []
    labels.extend([""] * (width-len(labels)))
    sources, targets, _ = resolve_columns(labels, payload["scope"], hints)
    seen, edits, skipped = set(), {}, []
    for item in payload["rows"]:
        number, src, dst = item["excelRow"], item["sourceCol"], item["targetCol"]
        address = (item["sheet"], number, dst)
        if address in seen or item["sheet"] != "table" or not first <= number <= len(records) or src not in sources or dst not in targets:
            raise ValueError("表格记录坐标或语向不符")
        seen.add(address)
        row = records[number-1][0]
        if src > len(row) or row[src-1] != item["source"]:
            raise ValueError("文件原文已发生变化")
        if dst <= len(row) and not vacant(row[dst-1]):
            skipped.append(f"table!{get_column_letter(dst)}{number}")
            continue
        value = item["translation"]
        if not isinstance(value, str) or not value.strip():
            raise ValueError("译文为空")
        edits.setdefault(number, {})[dst] = value
    if payload.get("expected") is not None:
        expected = [(r["sheet"],r["excelRow"],r["targetCol"]) for r in payload["expected"]]
        if len(expected) != len(seen) or set(expected) != seen:
            raise ValueError("译文未覆盖映射的全部记录")
    if header:
        for target in hints["targets"]:
            if target["column"] > width:
                edits.setdefault(header, {})[target["column"]] = target["language"]
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        with staging.open("wb") as dest:
            dest.write(bom)
            for i, (values, original) in enumerate(records, 1):
                if i in edits:
                    for column, value in edits[i].items():
                        values.extend([""] * max(0, column-len(values)))
                        values[column-1] = value
                    line = io.StringIO(newline="")
                    csv.writer(line, delimiter=delimiter, lineterminator="\r\n").writerow(values)
                    original = line.getvalue()[:-2] + re.search(r"(\r\n|\r|\n)?\Z", original)[0]
                dest.write(original.encode(encoding))
        # Never replace the input or a concurrently published output.
        if os.name == "nt":
            os.rename(staging, output)
        else:
            os.link(staging, output)
    finally:
        staging.unlink(missing_ok=True)
    return {"written":len(seen)-len(skipped), "preserved":skipped}
