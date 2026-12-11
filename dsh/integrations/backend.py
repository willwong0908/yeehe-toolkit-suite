"""Excel and Feishu operations launched by the local DSH host."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import shutil
import sys
from contextlib import closing
from uuid import uuid4

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("YEEHE_DSH_REPO") or HERE.parents[1])
sys.path[:0] = [str(HERE), str(ROOT)]


def within(root, value):
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise ValueError("请选择当前项目文件夹中的文件")
    return path


def private_dir(module, workspace, session, *, create=True):
    fingerprint = hashlib.sha256(json.dumps([os.path.normcase(str(workspace)), session]).encode()).hexdigest()
    profile = Path(os.environ.get("DSH_HOME") or Path(os.environ["LOCALAPPDATA"]) / "YeeheToolkit/DSH")
    parent = profile.resolve() / "yeehe-tasks" / module
    target = parent / fingerprint
    if target.resolve() != target or not target.is_relative_to(profile.resolve()):
        raise ValueError("项目数据目录异常")
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def save_state(folder, value, key="latest", *, latest_task=False):
    with closing(sqlite3.connect(folder / "tasks.sqlite", timeout=15)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS state (id TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (key, json.dumps(value, ensure_ascii=False)))
        if latest_task:
            db.execute("INSERT OR REPLACE INTO state VALUES ('latest',?)", (json.dumps({"id": key}),))


def state(folder, key="latest"):
    if not (folder / "tasks.sqlite").exists():
        return {}
    with closing(sqlite3.connect(folder / "tasks.sqlite", timeout=15)) as db:
        row = db.execute("SELECT value FROM state WHERE id=?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def require_list(values, label):
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
        raise ValueError(f"请选择{label}")
    return list(dict.fromkeys(values))


def desktop_data():
    return Path(os.environ.get("DSH_HOME") or Path(os.environ["LOCALAPPDATA"]) / "YeeheToolkit/DSH").resolve()


def excel_path(workspace, value):
    if workspace is not None:
        return within(workspace, value)
    path = Path(str(value or "").strip().strip('"'))
    if not path.is_absolute():
        raise ValueError("请选择本机文件或文件夹，或粘贴完整路径")
    return path.resolve()


def display_path(workspace, path):
    return str(path) if workspace is None else path.relative_to(workspace).as_posix()


def output_folder(workspace, module):
    if workspace is None:
        subdir = {"Diff":"excel_diff", "跨 Excel":"cross_excel_merge"}[module]
        return desktop_data() / "output" / subdir
    return within(workspace, Path("译禾输出") / module)


def diff(workspace, folder, op, args):
    from term_extractor_app import diff_excel as engine
    query = str(args.get("query") or "")
    if op == "status":
        saved = state(folder, args.get("resultId") or "latest")
        if workspace is None and saved.get("resultId") and saved.get("diffVersion") != 2:
            return {**saved, "requiresRecompare": True}
        return saved
    if op in ("compare", "headers"):
        paths = []
        for key in ("left", "right"):
            if not str(args.get(key, "")).strip():
                raise ValueError("请选择两个文件或文件夹")
            path = excel_path(workspace, args[key])
            if not path.exists():
                raise ValueError("文件或文件夹不存在：" + str(args[key]))
            if path.is_file() and path.suffix.lower() not in engine.SUPPORTED_EXTENSIONS:
                raise ValueError("Diff 支持 .xlsx 和 .xlsm 工作簿")
            if workspace is not None and path.is_dir():
                for source in engine.scan_excel_files(str(path)):
                    within(workspace, source)
            paths.append(str(path))
        if workspace is None and Path(paths[0]).is_dir() != Path(paths[1]).is_dir():
            raise ValueError("请选择两个文件，或两个文件夹")
        if op == "headers":
            return engine.scan_field_match_headers(*paths)
        right_fields = args.get("fieldsB") or {}
        if not isinstance(right_fields, dict) or not all(isinstance(k, str) and isinstance(v, str) for k,v in right_fields.items()):
            raise ValueError("B 表的字段对应关系无效")
        result = engine.run_compare_to_cache(
            *paths, compare_mode=args.get("mode", "position"), reference_field=args.get("reference", ""),
            compare_fields=require_list(args.get("fields", []), "比对字段"),
            reference_b=args.get("referenceB",""), fields_b=right_fields,
            include_unmatched=args.get("unmatched") is True, ignore_case=args.get("ignoreCase") is True,
            trim_whitespace=args.get("trim") is True, preview_limit=1, cache_dir=folder)
        summary = {"diffVersion": 2, "resultId": result["result_id"], "total": result["total_count"], "meta": result["meta"],
                   "left": args["left"], "right": args["right"], "mode": args.get("mode", "position"),
                   "reference": args.get("reference",""), "fields":args.get("fields",[]),
                   "referenceB": args.get("referenceB",""), "fieldsB":right_fields,
                   "unmatched":args.get("unmatched") is True, "ignoreCase":args.get("ignoreCase") is True,
                   "trim":args.get("trim") is True}
        save_state(folder, summary)
        save_state(folder, summary, summary["resultId"])
        return summary
    if op == "clear" and workspace is None:
        with closing(sqlite3.connect(folder / "tasks.sqlite", timeout=15)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS state (id TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("DELETE FROM state WHERE id='latest' AND json_extract(value,'$.resultId')=?", (args.get("resultId"),))
        return {"cleared":True}
    result_id = args.get("resultId") or state(folder).get("resultId", "")
    if not re.fullmatch(r"[0-9a-f]{32}", result_id):
        raise ValueError("请先完成比对")
    cache = folder / (result_id + ".jsonl")
    if not cache.is_file():
        raise ValueError("当前会话没有此比对结果")
    if op == "page":
        return engine.read_cached_diff_preview(str(cache), query=query, offset=max(0,int(args.get("offset", 0))),
                                               limit=min(100,max(1,int(args.get("limit", 20)))))
    if op == "export":
        path = output_folder(workspace, "Diff") / ("差异清单_" + uuid4().hex[:10] + ".xlsx")
        result = engine.export_cached_diff_records(str(cache), str(path), query=query)
        return {"outputFile": display_path(workspace,path), "count": result["diff_count"]}
    if op == "highlight":
        side = args.get("side", "B")
        color = str(args.get("color") or "#FFF2CC")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color) or side not in ("A", "B"):
            raise ValueError("请选择有效的高亮颜色和目标文件")
        manifest = json.loads(Path(str(cache) + ".meta.json").read_text(encoding="utf-8"))
        for pair in manifest["pairs"]:
            excel_path(workspace, pair["file_path_" + side.lower()])
        changed, books = engine.apply_highlight_from_cache(str(cache), side, color, query=query)
        return {"changed": changed, "books": books}
    raise ValueError("未知比对操作")


def search(workspace, folder, op, args):
    from term_extractor_app import cross_excel as engine
    if op == "status":
        return state(folder, args.get("taskId") or "latest")
    root = excel_path(workspace, args.get("folder") or ".")
    outputs = output_folder(workspace, "跨 Excel").parent
    files = [excel_path(workspace, p) for p in engine.get_all_excel_files(str(root))
             if (workspace is None and root.is_relative_to(outputs)) or not p.is_relative_to(outputs)]
    if op == "scan":
        result = engine.scan_cross_excel_folder(str(root), files=files)
        return {"headers": result["headers"], "files": [display_path(workspace,p) for p in files]}
    if op == "search":
        from openpyxl.utils.cell import get_column_letter
        maximum = 2000 if workspace is None else 500
        result = engine.search_excel_rows(str(root), args.get("query", ""), min(maximum,max(1,int(args.get("limit", 300 if workspace is None else 50)))),
                                          files=files, include_headers=workspace is None)
        for item in result["items"]:
            item["path"] = display_path(workspace, root / item["relative_path"])
            item["cell"] = get_column_letter(item["matched_columns"][0] + 1) + str(item["row_index"])
        return result
    if op == "merge":
        result = engine.merge_excel_files_by_headers(str(root), require_list(args.get("headers"), "表头"),
                    args.get("keepFormat", True) is True, files=files, output_dir=output_folder(workspace, "跨 Excel"))
        result = {"op": op, "outputFile": display_path(workspace,Path(result["output_file"])),
                  "rowCount":result["row_count"],"columnCount": result["column_count"],"headers":result["selected_headers"]}
        save_state(folder, result)
        save_state(folder, result, result["outputFile"])
        return result
    raise ValueError("未知检索操作")


def dispatch(request):
    module, op = request["module"], request["op"]
    if op in ("_busy", "_remove") and module in ("diff", "search", "feishu"):
        folder = private_dir(module, Path(request["workspace"]).resolve(), request["sessionId"], create=False)
        for lock_file in folder.glob("*.lock.sqlite"):
            with closing(sqlite3.connect(lock_file, timeout=0)) as db:
                try:
                    db.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError:
                    if op == "_busy":
                        return {"busy": True}
                    raise ValueError("该项目正在传输，完成后可以删除")
        if op == "_remove" and folder.is_dir():
            shutil.rmtree(folder)
        return {"busy": False}
    if module == "table" and op == "read":
        from term_extractor_app.ai_review.readers import physical_table_page
        workspace = Path(request["workspace"]).resolve(strict=True)
        path = within(workspace, request["file"])
        limit = request.get("limit", 20)
        if type(limit) is int:
            limit = min(limit, 100)
        return physical_table_page(path, request.get("fileName") or path.name, request.get("sheet"),
                                   request.get("offset", 0), limit, view=request.get("view","rows"),
                                   sheet_offset=request.get("sheetOffset",0), column_offset=request.get("columnOffset",0),
                                   cell_offset=request.get("cellOffset",0), cell_chars=request.get("cellChars",256))
    if module == "feishu":
        import feishu
        return feishu.execute(request)
    actions = {"diff": diff, "search": search}
    if module not in actions:
        raise ValueError("未知功能")
    if request.get("entry") == "excel-desktop":
        workspace = None
        folder = desktop_data() / "yeehe-excel-desktop" / module
        folder.mkdir(parents=True, exist_ok=True)
    else:
        workspace = Path(request["workspace"]).resolve(strict=True)
        folder = private_dir(module, workspace, request["sessionId"])
    if op in ("open", "openFolder"):
        from term_extractor_app.open_utils import open_spreadsheet_cell, open_path, open_folder
        path = excel_path(workspace, request["path"])
        if path.suffix.casefold() not in (".xlsx", ".xlsm", ".xls") or not path.is_file():
            raise ValueError("请选择现有 Excel 文件")
        if op == "openFolder":
            if workspace is not None or path.parent != output_folder(None, "Diff" if module=="diff" else "跨 Excel"):
                raise ValueError("请选择此工具导出的文件")
            open_folder(path.parent)
        elif request.get("sheet"):
            open_spreadsheet_cell(path, request["sheet"], request.get("cell") or "A1")
        else:
            open_path(path)
        return {"opened":True}
    return actions[module](workspace, folder, op, request)


if __name__ == "__main__":
    try:
        reply = {"ok": True, "data": dispatch(json.load(sys.stdin))}
    except Exception as exc:
        reply = {"ok": False, "error": str(getattr(exc, "detail", None) or exc)}
    print(json.dumps(reply, ensure_ascii=False, default=str))
