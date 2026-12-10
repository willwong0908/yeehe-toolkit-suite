"""Local XLSX task operations for the Yeehe DSH preprocessing pilot."""

import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from itertools import chain, islice
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

HERE = Path(__file__).resolve().parent
repo = Path(os.environ.get("YEEHE_DSH_REPO") or HERE.parents[1])
sys.path.insert(0, str(repo))
sys.path.insert(0, str(HERE))
from document_sources import ADAPTERS, ALLOWED, cache_document, check_conversion, file_suffix, open_snapshot
if (HERE / "excel_streaming.py").is_file():
    # The standalone plugin includes a copy of the toolkit's streaming reader.
    sys.path.insert(0, str(HERE))
    from excel_streaming import cell_text, data_rows, page, source_table_rows
else:
    from term_extractor_app.excel_streaming import cell_text, data_rows, page, source_table_rows


def required_text(request, key):
    value = request.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"缺少有效的 {key}")
    return value.strip()


def integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须是 {minimum} 至 {maximum} 之间的整数")
    return value


def scoped_directory(workspace, session):
    identity = json.dumps([os.path.normcase(str(workspace)), session], ensure_ascii=False)
    key = hashlib.sha256(identity.encode()).hexdigest()
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(base) / "YeeheToolkit" / "DshPreprocess" / key


def source_file(workspace, value):
    relative = Path(value)
    if relative.anchor or ".." in relative.parts or relative.suffix.lower() not in ALLOWED:
        raise ValueError("请使用项目内受支持源文件的相对路径或聊天附件 ID")
    path = (workspace / relative).resolve()
    if not path.is_relative_to(workspace) or not path.is_file():
        raise ValueError("所选 Excel 文件不在工作区内或已经移走")
    return path


def request_source(request, workspace, directory):
    value = required_text(request, "file")
    if request.get("_attachments"):
        from classic import attachment_map, attachment_path
        item = attachment_map(request).get(value)
        if item:
            path = attachment_path(item, directory)
            check_conversion(path, item["name"])
            return path, value if item.get("projectSource") else item["name"], True
    path = source_file(workspace, value)
    check_conversion(path, value)
    return path, path.relative_to(workspace).as_posix(), False


PREVIEW_LIMIT = 256
ID_HEADER = re.compile(r"^(?:(?:text|row|entry|string|segment|行|文本|条目)?[\s_-]*(?:id|key|编号|序号|标识)|no\.?|序号|行号)$", re.I)
SOURCE_METADATA = re.compile(r"(?:source|target|原文|源文|译文)[\s_-]*(?:id|key|language|locale|length|count|语种|语言|字数|长度|编号|标识)(?:$|[\s_(-])", re.I)
LANGUAGE_HEADER = re.compile(
    r"^(?:en|zh|ja|ko|de|fr|es|pt|tr|ru|it|th|vi|ar|pl|id)(?:[-_][a-z]{2,4})*$|"
    r"^(?:english|chinese|japanese|korean|german|french|spanish|portuguese|português|russian|turkish|"
    r"简体中文|繁体中文|中文|简中|繁中|英语|英文|日语|日文|日本語|韩语|葡萄牙语)(?:$|[\s_（(-])", re.I)
CONTEXT_HEADER = re.compile(r"备注|说明|类型|分类|说话人|角色|上下文|描述|译文|目标|context|comment|notes?|speaker|description|category|type|translation|target", re.I)
SOURCE_HEADER = re.compile(r"^(?:原文(?:文本)?|源文(?:本)?|源语言文本|source(?:[ _-]?text)?)(?:$|[\s（(:_-])|[(（]\s*source\s*[)）]", re.I)
MACHINE_VALUE = re.compile(r"^(?:[0-9\s.,+:%/_-]+|[A-Za-z0-9]+(?:[._:/-][A-Za-z0-9]+)+|[A-Za-z]{1,8}\d+)$", re.ASCII)
ORDINAL = re.compile(r"^(?:(?:id|row|text|entry|string)[_-]?)?\d+$", re.I)


def choose_column(columns, requested, probe, limited):
    if requested is not None:
        if not isinstance(requested, str) or not re.fullmatch(r"[A-Za-z]{1,3}", requested.strip()):
            raise ValueError("请选择列字母，如 A 或 B")
        index = column_index_from_string(requested.strip().upper())
        if index > 16384 or (index > len(columns) and not limited):
            raise ValueError("所选列超出该工作表的实际范围")
        return index
    explicit = [i for i, header in enumerate(columns, 1) if SOURCE_HEADER.search(header) and not SOURCE_METADATA.search(header)]
    if explicit:
        return explicit[0] if len(explicit) == 1 else None
    candidates = []
    for index, header in enumerate(columns, 1):
        if ID_HEADER.fullmatch(header) or SOURCE_METADATA.search(header) or CONTEXT_HEADER.search(header):
            continue
        values = [cell_text(row[index - 1]).strip() for _, row in probe if len(row) >= index]
        if LANGUAGE_HEADER.search(header) or any(any(c.isalpha() for c in value) and not MACHINE_VALUE.fullmatch(value) for value in values):
            candidates.append(index)
    return candidates[0] if len(candidates) == 1 else None


def sample_column(rows, column, header):
    # Per shape, keep the first five distinct examples and the most recent different one.
    # This bounds memory even if a user asks to sample an entire file of unique text.
    groups = {}
    total = scanned = 0
    for number, cells in rows:
        scanned += 1
        if not column or len(cells) < column:
            continue
        value = cell_text(cells[column - 1])
        if not value.strip():
            continue
        total += 1
        shape = (bool(re.search(r"<[^<>]+>|\{[^{}]+\}|\[[^\[\]]+\]|%[\w$]+|\\[a-z]", value)),
                 min(len(value) // 20, 3), bool(re.search(r"[。！？.!?]", value)))
        bucket = groups.setdefault(shape, {})
        if value in bucket:
            bucket[value][0] += 1
            continue
        if len(bucket) == 6:
            bucket.popitem()
        sample = {"row": number, "text": value[:400], "truncated": len(value) > 400}
        hints = (f"{name}={cell_text(other)[:100]}" for i, (name, other) in enumerate(zip(header, cells), 1)
                 if i != column and CONTEXT_HEADER.search(name) and cell_text(other).strip())
        context = " · ".join(islice(hints, 4))
        if context:
            sample["context"] = context
        bucket[value] = [1, sample]

    ranked = sorted((entry for group in groups.values() for entry in group.values()),
                    key=lambda entry: (-entry[0], entry[1]["row"]))
    first_of_shape = {min(group.values(), key=lambda entry: (-entry[0], entry[1]["row"]))[1]["row"]
                      for group in groups.values()}
    chosen = [sample for _, sample in ranked if sample["row"] in first_of_shape][:6]
    if len(chosen) < 6:
        chosen.extend([sample for _, sample in ranked if sample["row"] not in first_of_shape][:6 - len(chosen)])
    return total, scanned, sorted(chosen, key=lambda sample: sample["row"])


def store_meta(db, meta):
    db.execute("INSERT OR REPLACE INTO task VALUES (1,?)", (json.dumps(meta, ensure_ascii=False),))


@contextmanager
def source_rows(path, selected):
    if path.suffix == ".yhsegments":
        if selected and selected != "文档":
            raise ValueError("找不到指定的文档表。")
        with closing(open_snapshot(path)) as db:
            values = ((n, (text, location, context)) for n, text, location, context in
                      db.execute("SELECT n,source,location,context FROM segments ORDER BY n"))
            yield ["文档"], "文档", chain([(0, ("原文","段落标识","上下文"))], values)
        return
    if path.suffix.lower() not in (".xlf", ".xliff"):
        with source_table_rows(path, selected) as source:
            yield source
        return
    if selected and selected != "XLIFF":
        raise ValueError("找不到指定的工作表")
    from term_extractor_app.ai_review.xliff_reader import iter_xliff_sources
    with path.open("rb") as stream:
        rows = enumerate(iter_xliff_sources(stream), start=1)
        yield ["XLIFF"], "XLIFF", chain([(0, ("原文", "段落标识"))], rows)


def file_stamp(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def preview(request, workspace, directory):
    path, filename, attached = request_source(request, workspace, directory)
    stamp = file_stamp(path)
    table = path
    warnings = []
    if file_suffix(filename) in ADAPTERS:
        table, selection = cache_document(directory, path, filename, request)
        if table is None:
            return selection
        with closing(open_snapshot(table)) as cache:
            warnings = json.loads(cache.execute("SELECT warnings FROM metadata").fetchone()[0])
        if request.get("column", "A").upper() != "A":
            raise ValueError("文档按原文提取；段落位置和上下文是参考信息。")
    with source_rows(table, request.get("sheet")) as (sheets, sheet, rows):
        header_row = request.get("headerRow", 0 if table != path else 1)
        start = request.get("dataStartRow", header_row + 1)
        labels, rows = data_rows(rows, header_row, start)
        header = [cell_text(v).strip() for v in labels]
        probe = list(islice(rows, PREVIEW_LIMIT + 1))
        limited = len(probe) > PREVIEW_LIMIT
        head = probe[:PREVIEW_LIMIT]
        width = max([len(header), *(len(values) for _, values in head)])
        header.extend([""] * (width - len(header)))
        column = choose_column(header, request.get("column"), head, limited)
        if column and column > len(header):
            header.extend([""] * (column - len(header)))
        extended = limited and column and request.get("fullSample") is True
        sample_rows = chain(probe, rows) if extended else head
        total, scanned, samples = sample_column(sample_rows, column, header)
        if extended:
            limited = False
    columns = [{"column": get_column_letter(i), "header": name} for i, name in enumerate(header, 1)]
    examples = {}
    if not column:
        for i, info in enumerate(columns):
            values = (cell_text(row[i]) for _, row in head if len(row) > i)
            examples[info["column"]] = list(islice(dict.fromkeys(v[:100] for v in values if v.strip()), 2))
    if file_stamp(path) != stamp:
        raise ValueError("读取期间文件发生了变化，请重新预览")
    task_id = uuid4().hex
    meta = {"taskId": task_id, "file": filename, "sheets": sheets, "sheet": sheet,
            "columns": columns, "column": get_column_letter(column) if column else "", "columnExamples": examples,
            "scope": "", "total": total, "offset": 0, "status": "preview",
            "samples": samples, "previewLimited": limited, "previewRows": scanned,
            "schemaVersion": 2, "fileStamp": stamp, "headerRow": header_row, "dataStartRow": start}
    if table != path:
        meta["document"] = True
        meta["warnings"] = warnings
    if attached:
        meta["sourceRef"] = request["file"]
    directory.mkdir(parents=True, exist_ok=True)
    database = directory / (task_id + ".pending")
    try:
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("CREATE TABLE task (id INTEGER PRIMARY KEY, meta TEXT NOT NULL)")
            db.execute("CREATE TABLE attachment_source(path TEXT NOT NULL)")
            if attached:
                db.execute("INSERT INTO attachment_source VALUES (?)", (str(path),))
                original = next((f for f in request.get("_attachments",[]) if f["id"] == request["file"] and f.get("originalPath")),None)
                if original:
                    db.execute("CREATE TABLE office_source(path TEXT, version TEXT)")
                    db.execute("INSERT INTO office_source VALUES (?,?)",(original["originalPath"], original["version"]))
            if table != path:
                db.execute("CREATE TABLE document_snapshot(path TEXT NOT NULL)")
                db.execute("INSERT INTO document_snapshot VALUES (?)", (str(table),))
            store_meta(db, meta)
        database.replace(database.with_suffix(".sqlite"))
        return meta
    finally:
        database.unlink(missing_ok=True)


def task_summary(meta):
    return {k: v for k, v in meta.items() if k not in
            ("sheets", "columns", "samples", "columnExamples", "fileStamp", "previewRows", "previewLimited")}


def snapshot(workspace, db, meta):
    has_source = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='attachment_source'").fetchone()
    saved = db.execute("SELECT path FROM attachment_source").fetchone() if has_source else None
    path = Path(saved[0]) if saved else source_file(workspace, meta["file"])
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='office_source'").fetchone():
        original, version = db.execute("SELECT path,version FROM office_source").fetchone()
        with open(original, "rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != version:
                raise ValueError("预览后源文件已变化，请重新预览再确认范围")
    def check_stamp():
        if file_stamp(path) != meta["fileStamp"]:
            raise ValueError("预览后文件已变化，请重新预览再确认范围")
    check_stamp()
    # Keep DDL and all row inserts inside the caller's transaction.
    for ddl in (
        "CREATE TABLE source (seq INTEGER PRIMARY KEY, row_num INTEGER UNIQUE, value TEXT, group_key BLOB, context TEXT)",
        "CREATE TABLE work (seq INTEGER PRIMARY KEY, row_num INTEGER, occurrences INTEGER)",
        "CREATE TABLE locations (row_num INTEGER PRIMARY KEY, segment TEXT)",
        "CREATE TABLE batches (offset INTEGER PRIMARY KEY, size INTEGER NOT NULL, digest TEXT)",
        "CREATE TABLE terms (term TEXT NOT NULL, row_num INTEGER NOT NULL, category TEXT NOT NULL, PRIMARY KEY(term,row_num))",
    ):
        db.execute(ddl)
    index = column_index_from_string(meta["column"]) - 1
    is_xliff = meta.get("document") or path.suffix.casefold() in {".xliff", ".xlf"}
    table = Path(db.execute("SELECT path FROM document_snapshot").fetchone()[0]) if meta.get("document") else path
    with source_rows(table, meta["sheet"]) as (_, _, rows):
        header_row = meta.get("headerRow", 0 if is_xliff else 1)
        labels, rows = data_rows(rows, header_row, meta.get("dataStartRow", header_row + 1))
        header = [cell_text(v).strip() for v in labels]
        id_columns = {i for i, name in enumerate(header) if ID_HEADER.fullmatch(name)}
        hint_columns = {i for i, name in enumerate(header) if CONTEXT_HEADER.search(name)} | id_columns
        def entries():
            for number, values in rows:
                value = cell_text(values[index]) if len(values) > index else ""
                if not value.strip():
                    continue
                context = []
                for i, other in enumerate(values):
                    if i == index or other is None:
                        continue
                    raw = cell_text(other)
                    if not raw.strip() or (i in id_columns and ORDINAL.fullmatch(raw)):
                        continue
                    context.append((i, raw))
                # Segment identities may be scoped to an XLIFF unit. Never pool across units.
                identity = (value, context, number if is_xliff else None)
                group = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).digest()
                hints = " · ".join(islice((f"{header[i]}={v[:100]}" for i, v in context if i in hint_columns), 4))
                if is_xliff:
                    db.execute("INSERT INTO locations VALUES (?,?)", (number, values[1]))
                yield number, value, group, hints
        db.executemany("INSERT INTO source(row_num,value,group_key,context) VALUES (?,?,?,?)", entries())
    check_stamp()
    db.execute("CREATE INDEX source_group ON source(group_key)")
    db.execute("INSERT INTO work(row_num,occurrences) SELECT min(row_num),count(*) FROM source GROUP BY group_key ORDER BY min(row_num)")
    total, source_count = db.execute("SELECT count(*),coalesce(sum(occurrences),0) FROM work").fetchone()
    meta.update(total=total, sourceCount=source_count)


def confirm(request, db, meta, workspace):
    preference = "full"
    scope = required_text(request, "scope")
    if ILLEGAL_CHARACTERS_RE.search(scope) or len(scope) > 32767:
        raise ValueError("提取范围包含 Excel 不支持的字符或超出单元格长度")
    if meta["status"] == "preview":
        if not meta["column"]:
            raise ValueError("请先选择原文列并重新预览")
        if meta.get("schemaVersion") == 2:
            snapshot(workspace, db, meta)
        if not meta["total"]:
            raise ValueError("该列没有可提取的文本，请重新选择工作表或原文列")
        meta.update(status="confirmed", scope=scope, reviewPreference=preference)
        store_meta(db, meta)
    elif meta["scope"] != scope:
        raise ValueError("任务已固定提取范围；变更范围请重新预览文件")
    return task_summary(meta)


def batch(request, db, meta):
    offset = integer(request.get("offset", meta["offset"]), "offset", 0, meta["total"])
    if offset != meta["offset"]:
        raise ValueError(f"请从当前进度 {meta['offset']} 读取下一批")
    limit = integer(request.get("limit", 20), "limit", 1, 50)
    previous = db.execute("SELECT size FROM batches WHERE offset=?", (offset,)).fetchone()
    rows = []
    chars = 0
    size = previous[0] if previous else limit
    if meta.get("schemaVersion") == 2:
        query = """SELECT s.row_num,s.value,s.context,w.occurrences FROM work w JOIN source s ON s.row_num=w.row_num
                   WHERE w.seq>? ORDER BY w.seq LIMIT ?"""
    else:
        query = "SELECT row_num,value,'',1 FROM source WHERE seq>=? ORDER BY seq LIMIT ?"
    for row_num, value, context, occurrences in db.execute(query, (offset, size)):
        length = len(value) + len(context)
        if not previous and rows and chars + length > 6000:
            break
        item = {"row": row_num, "text": value}
        if context:
            item["context"] = context
        if occurrences > 1:
            item["occurrences"] = occurrences
        rows.append(item)
        chars += length
    if rows and not previous:
        db.execute("INSERT INTO batches(offset,size) VALUES (?,?)", (offset, len(rows)))
    return {"taskId": meta["taskId"], "scope": meta["scope"], "offset": offset,
            "nextOffset": offset + len(rows), "total": meta["total"], "rows": rows}


def commit(request, db, meta):
    offset = integer(request.get("offset"), "offset", 0, meta["total"])
    saved = db.execute("SELECT size,digest FROM batches WHERE offset=?", (offset,)).fetchone()
    if saved is None:
        raise ValueError("请先读取该批原文，再提交结果")
    size, digest = saved
    items = request.get("terms")
    if not isinstance(items, list):
        raise ValueError("terms 必须是数组，无术语时请提交空数组")
    grouped = meta.get("schemaVersion") == 2
    if grouped:
        query = """SELECT s.row_num,s.value FROM work w JOIN source s ON s.row_num=w.row_num
                   WHERE w.seq>? AND w.seq<=?"""
    else:
        query = "SELECT row_num,value FROM source WHERE seq>=? AND seq<?"
    texts = dict(db.execute(query, (offset, offset + size)))
    terms = {}
    for item in items:
        if not isinstance(item, dict) or type(item.get("row")) is not int or item["row"] not in texts:
            raise ValueError("术语必须引用当前批次的 Excel 行号")
        term = required_text(item, "term")
        row = item["row"]
        category = item.get("category", "")
        if term not in texts[row]:
            raise ValueError(f"第 {row} 行中找不到提交的术语，请逐字引用原文")
        if not isinstance(category, str) or len(category) > 100 or ILLEGAL_CHARACTERS_RE.search(category):
            raise ValueError("术语分类必须是 100 字以内的文本")
        category = category.strip()
        if (term, row) in terms and terms[term, row] != category:
            raise ValueError("同一行中的同一术语不能提交不同分类")
        terms[term, row] = category
    records = sorted((term, row, cat) for (term, row), cat in terms.items())
    actual = hashlib.sha256(json.dumps(records, ensure_ascii=False).encode()).hexdigest()
    if digest is not None:
        if digest != actual:
            raise ValueError("该批已经提交，重复提交的结果不一致")
        return task_summary(meta)
    if offset != meta["offset"]:
        raise ValueError("只能按顺序提交当前批次")
    if grouped:
        db.executemany("""INSERT INTO terms SELECT ?,s.row_num,? FROM source representative
                          JOIN source s ON s.group_key=representative.group_key WHERE representative.row_num=?""",
                       ((term, category, row) for term, row, category in records))
    else:
        db.executemany("INSERT INTO terms VALUES (?,?,?)", records)
    db.execute("UPDATE batches SET digest=? WHERE offset=?", (actual, offset))
    meta["offset"] += size
    store_meta(db, meta)
    return task_summary(meta)


def export_table(workbook, title, headings, rows):
    for n, values in enumerate(rows):
        if n % 1048575 == 0:
            part = n // 1048575 + 1
            sheet = workbook.create_sheet(title if part == 1 else f"{title} {part}")
            sheet.append(headings)
        cells = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"  # Project strings starting with "=" are literal text.
            cells.append(cell)
        sheet.append(cells)
    if title not in workbook.sheetnames:
        workbook.create_sheet(title).append(headings)


def prepare_review(db, meta):
    import term_review
    db.execute("CREATE INDEX IF NOT EXISTS terms_by_row ON terms(row_num)")
    grouped = meta.get("schemaVersion") == 2
    query = ("SELECT s.row_num,s.value,s.context,w.occurrences FROM work w JOIN source s ON s.row_num=w.row_num ORDER BY w.seq"
             if grouped else "SELECT row_num,value,'',1 FROM source ORDER BY seq")
    area = meta["sheet"] + "/" + meta["column"]
    def inputs():
        for row, text, context, count in db.execute(query):
            terms = dict(db.execute("SELECT term,category FROM terms WHERE row_num=? ORDER BY term", (row,)))
            yield row, text, context, terms, count, area
    meta["review"] = term_review.plan(db, inputs(), meta.get("reviewPreference", "full"))
    meta["status"] = "reviewing"
    store_meta(db, meta)


def apply_review(db, meta):
    grouped = meta.get("schemaVersion") == 2
    locations = ("SELECT row_num FROM source WHERE group_key=(SELECT group_key FROM source WHERE row_num=?)"
                 if grouped else "SELECT row_num FROM source WHERE row_num=?")
    for row, op, term, category in db.execute("SELECT id,op,term,category FROM review_changes ORDER BY id,term"):
        if op == "remove":
            db.execute(f"DELETE FROM terms WHERE term=? AND row_num IN ({locations})", (term,row))
        else:
            db.execute(f"INSERT OR REPLACE INTO terms SELECT ?,row_num,? FROM ({locations})", (term,category,row))


def review_step(request, workspace, db, meta):
    import term_review
    if meta["status"] == "finished":
        return task_summary(meta)
    if meta["status"] != "reviewing":
        raise ValueError("请先完成初提并生成复核清单")
    stats = meta["review"]
    cursor = integer(request.get("cursor"), "cursor", 0, stats["checked"])
    if cursor < stats["checked"]:
        return task_summary(meta)
    previous_errors = stats.get("invalidReplies",0)
    try:
        term_review.run_page(db, stats, meta["scope"], request.get("_identity") or {})
    except ValueError:
        # Parser failures can still be billed. Keep measured usage and retry the same rows.
        store_meta(db, meta)
        db.commit()
        if stats.get("invalidReplies",0) > previous_errors and stats.get("retriesHere") == 1:
            return task_summary(meta)
        raise
    store_meta(db, meta)
    db.commit()  # Export failure must not require a second model call.
    db.execute("BEGIN IMMEDIATE")
    meta = json.loads(db.execute("SELECT meta FROM task WHERE id=1").fetchone()[0])
    return finish(workspace, db, meta)


def review_metrics(stats):
    return [("复核方式", "全量" if stats["mode"] == "full" else "重点"),
                        ("含术语的待复核条数",stats["total"]), ("实际复核条数",stats["checked"]),
                        ("复核覆盖原始行数",stats["coveredRows"]), ("扩查条数",stats["planned"]-stats["initialPlanned"]),
                        ("补入",stats["added"]), ("移除",stats["removed"]), ("改分类",stats["reclassified"]),
                        ("已记录输入 token",stats["promptTokens"]), ("已记录输出 token",stats["completionTokens"]),
                        ("用量记录完整", "否" if stats.get("usageIncomplete") else "是")]

def finish(workspace, db, meta):
    if meta["offset"] != meta["total"]:
        raise ValueError(f"尚有 {meta['total'] - meta['offset']} 条原文未提交")
    output = workspace / "译禾输出" / "文件预处理" / meta["taskId"] / "术语提取.xlsx"
    if output.resolve() != output:
        raise ValueError("输出目录包含重定向，请使用工作区内的独立输出目录")
    if meta["status"] == "finished" and output.is_file():
        return task_summary(meta)
    if meta["status"] != "finished":
        if "review" not in meta:
            prepare_review(db, meta)
        stats = meta["review"]
        if stats["checked"] != stats["planned"]:
            return task_summary(meta)
        apply_review(db, meta)
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook(write_only=True)
    term_count = db.execute("SELECT COUNT(DISTINCT term) FROM terms").fetchone()[0]
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".xlsx", delete=False) as f:
        temp = Path(f.name)
    try:
        export_table(workbook, "术语", ["术语原文", "术语分类", "命中行数"], db.execute(
            "SELECT term,group_concat(DISTINCT nullif(category,'')),COUNT(*) FROM terms "
            "GROUP BY term ORDER BY COUNT(*) DESC,term"))
        locations = meta.get("document") or Path(meta["file"]).suffix.lower() in (".xlf",".xliff")
        headers = ["术语原文", "术语分类", "来源文件", "工作表", "列", "段落序号" if locations else "行号", "原文"]
        sql = "SELECT t.term,t.category,?,?,?,t.row_num,s.value"
        if locations:
            sql += ",loc.segment"
            headers.append("段落标识")
        sql += " FROM terms t JOIN source s ON t.row_num=s.row_num"
        if locations:
            sql += " JOIN locations loc ON loc.row_num=t.row_num"
        export_table(workbook, "来源", headers, db.execute(sql+" ORDER BY t.term,t.row_num",(meta["file"],meta["sheet"],meta["column"])))
        export_table(workbook, "任务", ["原文件", "工作表", "原文列", "已处理条目", "提取范围"], [
            (meta["file"], meta["sheet"], meta["column"], meta.get("sourceCount", meta["total"]), meta["scope"])])
        if "review" in meta:
            stats = meta["review"]
            export_table(workbook, "复核概况", ["项目","结果"], review_metrics(stats))
            export_table(workbook, "复核变更", ["代表行号","操作","术语","原分类","新分类","理由","对应原文"],
                         db.execute("""SELECT c.id,CASE c.op WHEN 'add' THEN '补入' WHEN 'remove' THEN '移除' ELSE '改分类' END,
                         c.term,c.previous,c.category,c.reason,r.source FROM review_changes c JOIN review_rows r ON r.id=c.id
                         ORDER BY c.id,c.term"""))
        workbook.save(temp)
        os.replace(temp, output)
    finally:
        workbook.close()
        temp.unlink(missing_ok=True)
    meta.update(status="finished", outputFile=output.relative_to(workspace).as_posix(), termCount=term_count)
    store_meta(db, meta)
    return task_summary(meta)


def learn_from_task(request, directory, classic):
    from term_extractor_app.models import NonTransRegexRow
    task_id = required_text(request, "taskId")
    if not re.fullmatch(r"[0-9a-f]{32}", task_id):
        raise ValueError("无效的任务编号")
    db_file = directory / (task_id + ".sqlite")
    if not db_file.is_file():
        raise ValueError("该项目没有这次原文快照")
    examples = request.get("examples")
    if not isinstance(examples, list) or not 1 <= len(examples) <= 3:
        raise ValueError("请引用本任务的 1 至 3 个真实 Tag 样例")
    values = []
    with closing(sqlite3.connect(db_file.as_uri()+"?mode=ro", uri=True)) as db:
        meta = json.loads(db.execute("SELECT meta FROM task WHERE id=1").fetchone()[0])
        if meta["status"] == "preview":
            raise ValueError("请先确认本次提取范围")
        for item in examples:
            value = required_text(item, "text")
            row = db.execute("SELECT value FROM source WHERE row_num=?", (item.get("row"),)).fetchone()
            if not row or value not in row[0] or not re.search(r"[^\w\s]", value):
                raise ValueError("样例须为指定原文行内实际出现的 Tag 或格式标记")
            values.append(value)
    pattern = required_text(request, "pattern")
    if len(pattern) > 500 or any(len(v) > 256 for v in values):
        raise ValueError("Tag 或表达式过长")
    lock = classic.own_lock(directory)
    if lock is None:
        raise ValueError("当前项目正在批量处理，请在结束后保存新规则")
    try:
        library = classic.project_library(directory)
        row = NonTransRegexRow("", "", required_text(request, "name"), pattern, "empty",
                               required_text(request, "elementType"), examples=values)
        return {"added": classic.learn_rows(library, [row], explain_rejection=True), "examples": values}
    finally:
        lock.close()


def dispatch(request):
    if not isinstance(request, dict):
        raise ValueError("请求必须是 JSON 对象")
    workspace = Path(required_text(request, "workspace"))
    op = required_text(request, "op")
    internal = op in ("_busy", "_remove")
    if not workspace.is_absolute() or (not internal and not workspace.is_dir()):
        raise ValueError("请选择一个可访问的本地工作区")
    workspace = workspace.resolve()
    directory = scoped_directory(workspace, required_text(request, "sessionId"))
    if internal:
        import shutil
        if directory.resolve() != directory.absolute() or not re.fullmatch("[a-f0-9]{64}", directory.name):
            raise ValueError("项目预处理数据目录异常")
        busy = False
        if (directory / "classic.sqlite").is_file():
            sys.path.insert(0, str(HERE))
            import classic
            busy = classic.read_status(directory).get("status") == "running"
        if op == "_remove" and directory.is_dir():
            if busy:
                raise ValueError("文件预处理还在运行")
            shutil.rmtree(directory)
        return {"busy": busy}
    if op=="history":
        items=[]
        if not directory.is_dir():
            return {"items":items}
        for database in directory.glob("*.sqlite"):
            if not re.fullmatch("[a-f0-9]{32}",database.stem):
                continue
            with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
                row=db.execute("SELECT meta FROM task WHERE id=1").fetchone()
            if row:
                item=task_summary(json.loads(row[0]))
                if item.get("status") in {"confirmed","reviewing","finished"}:
                    items.append({**item,"started":database.stat().st_mtime})
        if (directory/"classic.sqlite").exists():
            sys.path.insert(0,str(HERE))
            import classic
            current=classic.read_status(directory)
            with closing(classic.db_open(directory)) as db:
                classic_rows=[json.loads(row[0]) for row in db.execute("SELECT summary FROM jobs WHERE job!=?",(current.get("job",""),))]
            if current.get("job"):
                classic_rows.append(current)
            items.extend(classic_rows)
        return {"items":sorted(items,key=lambda item:item.get("started",0))}
    if op.startswith("classic_") or op in ("inspect_source", "tag_library", "tag_learn", "resourceCatalog"):
        sys.path.insert(0, str(HERE))
        import classic
        if op != "tag_learn":
            return classic.dispatch(request, workspace, directory)
        return learn_from_task(request, directory, classic)
    if op == "read_rows":
        path, filename, _ = request_source(request, workspace, directory)
        if file_suffix(filename) in ADAPTERS:
            path, selection = cache_document(directory, path, filename, request)
            if path is None:
                return selection
        with source_rows(path, request.get("sheet")) as (sheets, sheet, rows):
            return {"sheets": sheets, "sheet": sheet, **page(rows, request.get("offset", 0), request.get("limit", 20),
                    column_offset=request.get("columnOffset", 0), cell_offset=request.get("cellOffset", 0))}
    if op == "preview":
        return preview(request, workspace, directory)
    if op == "status" and request.get("taskId") is None:
        databases = (p for p in directory.glob("*.sqlite") if re.fullmatch(r"[a-f0-9]{32}", p.stem))
        database = max(databases, key=lambda path: path.stat().st_mtime_ns, default=None)
        if database is None:
            return {"status": "empty"}
    else:
        task_id = required_text(request, "taskId")
        if not re.fullmatch("[a-f0-9]{32}", task_id):
            raise ValueError("无效任务编号")
        database = directory / (task_id + ".sqlite")
    if not database.is_file():
        raise ValueError("当前会话中没有该任务")
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=30)) as db, db:
        if op not in ("status", "open_result"):
            db.execute("BEGIN IMMEDIATE")
        meta = json.loads(db.execute("SELECT meta FROM task WHERE id=1").fetchone()[0])
        if op == "status":
            return meta if meta["status"] == "preview" else task_summary(meta)
        if op == "open_result":
            if meta.get("status")!="finished" or not meta.get("outputFile"):
                raise ValueError("这次提取尚未生成结果文件")
            output=(workspace/meta["outputFile"]).resolve(strict=True)
            if not output.is_relative_to(workspace) or output.suffix.lower()!=".xlsx":
                raise ValueError("无效的结果文件")
            from term_extractor_app.open_utils import open_path
            open_path(output)
            return {"opened":True}
        if op == "confirm":
            return confirm(request, db, meta, workspace)
        if meta["status"] == "preview":
            raise ValueError("请先确认提取范围")
        if op == "review_step":
            return review_step(request, workspace, db, meta)
        if op == "batch":
            return batch(request, db, meta)
        if op == "commit":
            return commit(request, db, meta)
        if op == "advance":
            commit(request, db, meta)
            if meta["offset"] == meta["total"]:
                return finish(workspace, db, meta)
            return batch({"limit": request.get("limit", 40)}, db, meta)
        if op == "finish":
            return finish(workspace, db, meta)
        raise ValueError("未知文件预处理操作")


def main():
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        response = {"ok": True, "data": dispatch(request)}
    except (BadZipFile, InvalidFileException):
        response = {"ok": False, "error": "无法读取工作簿，请确认文件是有效的未加密 .xlsx 文件"}
    except (ValueError, OSError, sqlite3.Error) as error:
        response = {"ok": False, "error": str(error)}
    except Exception as error:
        # A damaged XLSX can fail at multiple XML/workbook parsing boundaries.
        response = {"ok": False, "error": f"本地文件处理失败（{type(error).__name__}），请检查工作簿并重试"}
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n")


if __name__ == "__main__":
    main()
