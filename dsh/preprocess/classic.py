"""Session-owned batch preprocessing and the local Tag library."""
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from uuid import uuid4

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("YEEHE_DSH_REPO") or HERE.parents[1])
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))
from document_sources import ADAPTERS, ALLOWED, cache_document, check_conversion, file_suffix, read as read_document


def input_files(path):
    if path.is_file():
        yield path
        return
    def redirected(entry):
        return entry.is_symlink() or bool(getattr(entry.lstat(), "st_file_attributes", 0) & 0x400)
    def report_error(error):
        raise error
    for parent, dirs, names in os.walk(path, onerror=report_error):
        folder = Path(parent)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "译禾输出" and not redirected(folder / d))
        for name in sorted(names):
            entry = folder / name
            if not name.startswith((".", "~$")) and entry.suffix.casefold() in ALLOWED and not redirected(entry):
                yield entry


def attachment_map(request):
    return {f["id"]: f for f in request.get("_attachments") or []}


def attachment_path(item, root):
    name = Path(item.get("adapterName") or item["name"]).name
    source = Path(item["path"]).resolve(strict=True)
    suffix = Path(name).suffix.casefold()
    if suffix not in ALLOWED or not source.is_file():
        raise ValueError("附件格式不支持文件预处理。")
    if source.suffix.casefold() == suffix:
        return source
    # DSH can store a blob under an extensionless name. Readers select their
    # adapter from the suffix; keep this view in the session's private cache.
    stamp = source.stat()
    key = hashlib.sha256(json.dumps([item["id"], str(source), stamp.st_size, stamp.st_mtime_ns]).encode()).hexdigest()
    folder = root / "inputs" / key
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ("input" + suffix)
    if not target.is_file():
        part = folder / (uuid4().hex + ".tmp")
        try:
            try:
                os.link(source, part)
            except OSError:
                shutil.copyfile(source, part)
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
    return target


def inspect(workspace, value, include_headers=True, selected_paths=None, attachments=None, root=None):
    attachments = attachments or {}
    chat = {key:item for key,item in attachments.items() if not item.get("projectSource")}
    entries = []
    if value in attachments:
        keys = [value]
    elif value is None and chat:
        keys = list(chat) if selected_paths is None else [k for k in selected_paths if k in chat]
    else:
        keys = []
    for key in keys:
        item = attachments[key]
        if Path(item["name"]).suffix.casefold() in ALLOWED:
            entries.append((key, attachment_path(item, root), item["name"]))
    scan_project = value not in attachments if value is not None else (
        not chat or selected_paths is not None and any(k not in chat for k in selected_paths)
    )
    if scan_project:
        path = (workspace / (value or ".")).resolve(strict=True)
        if not path.is_relative_to(workspace):
            raise ValueError("请选择项目内的文件或文件夹")
        for entry in input_files(path):
            relative = entry.relative_to(workspace).as_posix()
            if selected_paths is not None and relative not in selected_paths:
                continue
            if not entry.resolve().is_relative_to(workspace):
                raise ValueError("文件移出了当前项目")
            item = attachments.get(relative)
            entries.append((relative, attachment_path(item, root) if item else entry, entry.name))
    files = []
    for relative, entry, name in entries:
        suffix = file_suffix(name)
        if not entry.is_file() or name.startswith("~$") or suffix not in ALLOWED:
            continue
        sheets = {}
        field_options = {}
        if suffix in ADAPTERS:
            if include_headers and suffix in {".xml", ".json", ".jsonl", ".ndjson"}:
                result = read_document(entry, name, {})
                if result.get("state") == "needs_selection":
                    field_options = {k:v for k,v in result.items() if k in ("state","fields","fieldCount","nextOffset")}
        elif include_headers and suffix in {".csv", ".tsv"}:
            with entry.open("rb") as binary:
                utf16 = binary.read(2) in (b"\xff\xfe", b"\xfe\xff")
            for encoding in (("utf-16",) if utf16 else ("utf-8-sig", "gb18030")):
                try:
                    with entry.open(encoding=encoding, newline="") as stream:
                        sheets = {suffix[1:].upper(): [s.strip() for s in next(csv.reader(stream,delimiter="\t" if suffix == ".tsv" else ","), []) if s.strip()]}
                    break
                except UnicodeDecodeError:
                    if encoding != "utf-8-sig":
                        raise ValueError("无法识别 CSV 编码")
        elif include_headers and suffix not in (".xlf", ".xliff"):
            check_conversion(entry, name)
            from term_extractor_app.core import read_excel_header_metadata
            meta=read_excel_header_metadata(entry)
            sheets={s:[c["header"] for c in cols] for s,cols in meta["columns_by_sheet"].items()}
        kind = "document" if suffix in ADAPTERS else "csv" if suffix in {".csv",".tsv"} else "excel"
        files.append({"path":relative,"name":name,**({"fileId":relative} if relative in chat else {}),"headers":list(dict.fromkeys(h for cols in sheets.values() for h in cols)),
                      "sheets":sheets,"type":kind, **field_options})
    if not files:
        raise ValueError("未找到可提取的表格或文档。")
    types={f["type"] for f in files}
    return {"files": files, "fileType": next(iter(types)) if len(types)==1 else "mixed"}


def mapped_input(workspace, request, root=None):
    from term_extractor_app.models import TaskInput
    chosen=request.get("files")
    if chosen is not None and (not isinstance(chosen,list) or not chosen):
        raise ValueError("请选择至少一个文件")
    overrides={item["path"]:item for item in chosen or []}
    attachments = attachment_map(request)
    legacy_headers = not overrides or any("layouts" not in v for v in overrides.values()
                                          if file_suffix(attachments.get(v["path"], {}).get("name",v["path"])) not in ADAPTERS)
    discovered = inspect(workspace, request.get("path"), include_headers=legacy_headers, attachments=attachments, root=root,
                         selected_paths=overrides if chosen is not None else None)
    if set(overrides)-{f["path"] for f in discovered["files"]}:
        raise ValueError("所选文件不属于刚读取的项目路径")
    paths,mappings,layouts,names_by_path=[],{},{},{}
    for f in discovered["files"]:
        if chosen is not None and f["path"] not in overrides:continue
        full=str(attachment_path(attachments[f["path"]],root) if f["path"] in attachments else workspace / f["path"])
        check_conversion(Path(full), f["name"])
        display = f["name"] if f.get("fileId") else f["path"]
        config=overrides.get(f["path"],{})
        if f["type"] == "document":
            if root is None:
                from backend import scoped_directory
                root = scoped_directory(workspace, "classic")
            cached, selection = cache_document(root, Path(full), display, config)
            if cached is None:
                raise ValueError(f["name"]+" 需要选择正文路径 fields。请用 read_rows 查看可选字段。")
            paths.append(str(cached))
            names_by_path[str(cached)] = display
            continue
        paths.append(full)
        names_by_path[full] = display
        if "layouts" in config:
            from openpyxl.utils import column_index_from_string
            from term_extractor_app.excel_streaming import source_table_rows, data_rows
            layouts[full] = config["layouts"]
            if not isinstance(layouts[full], dict) or not layouts[full]:
                raise ValueError("请选择需要处理的工作表")
            for sheet, layout in layouts[full].items():
                cols = layout.get("columns")
                if not sheet or not isinstance(cols,list) or not cols or any(not isinstance(c,str) or
                        not re.fullmatch("[A-Z]{1,3}",c) or column_index_from_string(c)>16384 for c in cols):
                    raise ValueError("请提供有效的原文列字母")
                with source_table_rows(Path(full),sheet):
                    data_rows(iter(()),layout.get("headerRow"),layout.get("dataStartRow"))
            continue
        names=config.get("headers",request.get("headers",[]))
        sheets=config.get("sheets")
        if not isinstance(names,list) or not all(isinstance(n,str) for n in names):
            raise ValueError("请按表头选择原文列")
        mapping={s:[h for h in cols if h in (sheets.get(s,[]) if isinstance(sheets,dict) else names)]
                 for s,cols in f["sheets"].items()}
        if not any(mapping.values()):
            raise ValueError(f["path"]+" 未选择有效的原文列")
        mappings[full]=mapping
    mode=request.get("mode","both")
    if mode not in ("term","nontrans","both"):raise ValueError("请选择提取方式")
    return TaskInput(str(workspace),"",request.get("language") or "自动检测",500,5000,file_type=discovered["fileType"],
                     extraction_mode="nontrans_only" if mode=="nontrans" else "terms",export_review_sheet=True,
                     input_files=paths,file_mappings=mappings,file_layouts=layouts,source_names=names_by_path,memoq_term_base_ids=request.get("termBaseIds") or [])


def db_open(root):
    db=sqlite3.connect(root/"classic.sqlite",timeout=12)
    db.execute("CREATE TABLE IF NOT EXISTS active(id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS jobs(job TEXT PRIMARY KEY, summary TEXT NOT NULL)")
    return db


def read(db):
    row=db.execute("SELECT value FROM active WHERE id=1").fetchone()
    return json.loads(row[0]) if row else {"status":"empty"}


def summary(data):
    row={k:data[k] for k in ("status","job","progress","total","message","outputFile","learned","scope","started","review") if k in data}
    files=(data.get("input") or {}).get("input_files") or []
    if files:
        names = data["input"].get("source_names") or {}
        row["file"]=names.get(files[0],Path(files[0]).name) + (" 等 "+str(len(files))+" 个文件" if len(files)>1 else "")
    return row


def archive(db, data):
    if data.get("job"):
        db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?)",(data["job"],json.dumps(summary(data),ensure_ascii=False)))


def write(db, data):
    db.execute("INSERT OR REPLACE INTO active VALUES (1,?)",(json.dumps(data,ensure_ascii=False),))
    archive(db,data)


def update(root, job, **fields):
    with closing(db_open(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current=read(db)
        if current.get("job")==job:
            current.update(fields)
            write(db,current)
        return current


def own_lock(root):
    db=sqlite3.connect(root/"classic-owner.sqlite",timeout=0)
    try:
        db.execute("BEGIN IMMEDIATE")
        return db
    except sqlite3.OperationalError:
        db.close()
        return None


def read_status(root, job=None):
    with closing(db_open(root)) as db:
        item=read(db)
        if job and job!=item.get("job"):
            row=db.execute("SELECT summary FROM jobs WHERE job=?",(job,)).fetchone()
            if not row: raise ValueError("本会话没有这次批处理任务")
            return json.loads(row[0])
    if item["status"]=="running" and time.time()-item.get("started",0)>20:
        lock=own_lock(root)
        if lock is not None:
            try:item=update(root,item["job"],status="stopped",message="上次运行中断，可以继续处理")
            finally:lock.close()
    return summary(item)


def project_library(root):
    root.mkdir(parents=True,exist_ok=True)
    path=root/"tag-rules.json"
    if not path.exists():
        temp=root/(uuid4().hex+".tmp")
        shutil.copyfile(REPO/"term_extractor_app/nontrans_builtin_regex_library.json",temp)
        try:
            # Publish a complete seed without replacing another worker's learning.
            if os.name == "nt":
                temp.rename(path)  # Atomic on Windows and refuses to overwrite an existing file.
            else:
                os.link(temp,path)
        except FileExistsError:
            pass
        finally:temp.unlink(missing_ok=True)
    return path


def learn_rows(library,rows, *, explain_rejection=False):
    from term_extractor_app.models import NonTransRegexRule
    from term_extractor_app.nontrans import load_builtin_nontrans_rules, save_builtin_nontrans_rules, validate_nontrans_rule
    rules=load_builtin_nontrans_rules(library)
    known={p for rule in rules for p in (rule.pattern,rule.open_pattern,rule.close_pattern,rule.empty_pattern) if p}
    added=0
    for row in rows:
        if not row.regex or not row.examples:continue
        if row.regex in known and not explain_rejection:continue
        identity=hashlib.sha256(row.regex.encode()).hexdigest()[:16]
        learn=NonTransRegexRule(rule_id="project-"+identity,name=row.name or "项目 Tag",pattern=row.regex,
              element_type=row.element_type,source="project",order_index=len(rules)+1,examples=list(row.examples[:3]))
        issues = validate_nontrans_rule(learn)
        if not issues and not all(re.fullmatch(row.regex, sample) for sample in learn.examples):
            issues.append("表达式须完整匹配每个 Tag 样例")
        if issues:
            if explain_rejection:
                raise ValueError("；".join(issues))
            continue
        if row.regex in known:continue
        rules.append(learn);known.add(row.regex);added+=1
    if added:
        temp=library.with_suffix(".new")
        save_builtin_nontrans_rules(rules,temp)
        temp.replace(library)
    return added


def worker(payload):
    root=Path(payload["root"])
    job=payload["job"]
    lock=own_lock(root)
    if lock is None:return
    try:
        with closing(db_open(root)) as db:
            data=read(db)
        if data["job"]!=job:return
        if data.get("stop"):
            update(root,job,status="stopped",message="已停止")
            return
        from term_extractor_app import storage
        project=root/"local"
        storage.get_app_root=lambda:project
        from term_extractor_app.models import TaskInput
        from term_extractor_app.pipeline import TermExtractionService
        from term_extractor_app.service_layer import ExtractionTaskFacade
        library=project_library(root)
        os.environ["YEEHE_NONTRANS_PROJECT_LIBRARY"]=str(library)
        learned=[]
        audit = {}
        class ProjectService(TermExtractionService):
            def source_term_review(self, runtime, reviewed):
                from classic_term_review import reconcile
                scope = data.get("scope") or "只收录有项目专属性的游戏术语，排除普通词和界面指令。"
                def progress(stats):
                    update(root,job,review=stats)
                    self._emit_progress(runtime,message=f"导出前复核：已核 {stats['checked']} / {stats['planned']} 条")
                result, stats, ledger = reconcile(runtime,reviewed,root,job,scope,"full",
                                                 payload["identity"],progress,self._check_cancelled)
                audit.update(ledger=ledger,records=runtime.source_records,stats=stats)
                return result

            async def _run_nontrans_regex_stage(self,*args,**kwargs):
                if data["mode"]=="term":
                    return {"sheet_rows":[],"regex_rows":[]}
                result=await super()._run_nontrans_regex_stage(*args,**kwargs)
                learned.extend(result["regex_rows"])
                return result
        paths=storage.get_app_paths()
        storage.ensure_directories(paths)
        facade=ExtractionTaskFacade(paths=paths,service_factory=ProjectService)
        settings=storage.build_default_settings()
        provider=settings.provider_settings["DeepSeek"]
        if any(k in payload["identity"] for k in ("provider","baseURL","protocol")):
            from term_extractor_app.dsh_provider import DshProviderSettings
            provider=DshProviderSettings.from_identity(payload["identity"])
            settings.provider_name=payload["identity"]["provider"]
            settings.provider_settings[settings.provider_name]=provider
        provider.api_key=payload["identity"]["key"]
        provider.model=payload["identity"].get("model") or provider.model
        scope=data.get("scope","").strip()
        if scope:
            for key in list(settings.prompt_templates):
                if key.endswith("system_prompt") and not key.startswith("nontrans"):
                    settings.prompt_templates[key]+="\n本项目确认的术语收录范围："+scope
        resume=payload.get("resume") and facade.can_resume()
        facade.start(None if resume else TaskInput.from_dict(data["input"]),resume=bool(resume),settings=settings)
        while not facade.wait(0.7):
            snapshot=facade.snapshot()
            latest=update(root,job,progress=snapshot.progress_current,total=snapshot.progress_total,message=snapshot.message or snapshot.stage_label)
            if latest.get("stop"):facade.stop()
        with closing(db_open(root)) as db:
            if read(db).get("stop"):
                update(root,job,status="stopped",message="已停止")
                return
        result=facade.snapshot()
        if result.output_file and Path(result.output_file).is_file() and not result.last_error:
            workspace=Path(data["workspace"])
            out=(workspace/"译禾输出"/"文件预处理"/job).resolve()
            if not out.is_relative_to(workspace):raise ValueError("输出目录移出了工作区")
            out.mkdir(parents=True,exist_ok=True)
            destination=out/Path(result.output_file).name
            staged=out/(uuid4().hex+".tmp")
            try:
                if data["mode"] != "nontrans":
                    from openpyxl import load_workbook
                    from classic_term_review import append_audit
                    with closing(load_workbook(result.output_file)) as book:
                        append_audit(book,**audit)
                        book.save(staged)
                else:
                    shutil.copyfile(result.output_file,staged)
                staged.replace(destination)
            finally:staged.unlink(missing_ok=True)
            count=learn_rows(library,learned)
            update(root,job,status="finished",outputFile=destination.relative_to(workspace).as_posix(),learned=count,message="提取完成")
        else:
            with closing(db_open(root)) as db:stopped=read(db).get("stop")
            update(root,job,status="stopped" if stopped else "failed",message=result.last_error or "处理未完成，可继续任务")
    except Exception as exc:
        msg=str(exc)
        key=payload.get("identity",{}).get("key")
        if key:msg=msg.replace(key,"[已隐藏]")
        update(root,job,status="failed",message=msg[:800])
    finally:lock.close()


def dispatch(request,workspace,root):
    root.mkdir(parents=True,exist_ok=True)
    op=request["op"]
    if op=="resourceCatalog":
        from term_extractor_app.ai_review.memoq_references import main as memoq_references
        return memoq_references({"op":"catalog","kind":"tb"})
    if op=="inspect_source":return inspect(workspace, request.get("path"), request.get("includeHeaders", True), attachments=attachment_map(request), root=root)
    if op=="tag_library":
        from term_extractor_app.nontrans import load_builtin_nontrans_rules
        return {"rules":[rule.to_dict() for rule in load_builtin_nontrans_rules(project_library(root))]}
    if op=="classic_status":return read_status(root,request.get("job"))
    if op=="classic_open":
        current=read_status(root,request.get("job"))
        if current.get("status")!="finished" or not current.get("outputFile"):raise ValueError("当前没有结果文件")
        path=(workspace/current["outputFile"]).resolve(strict=True)
        if not path.is_relative_to(workspace) or path.suffix.lower()!=".xlsx":raise ValueError("无效结果文件")
        from term_extractor_app.open_utils import open_path
        open_path(path)
        return {"opened":True}
    if op=="classic_stop":
        current=read_status(root)
        if current.get("status")=="running" and request.get("job",current["job"])==current["job"]:
            update(root,current["job"],stop=True,message="正在停止")
        return read_status(root)
    if op not in ("classic_start","classic_resume"):raise ValueError("未知批处理操作")
    identity=request.get("_identity")
    if not identity or not identity.get("key"):raise ValueError("当前模型缺少调用凭据，请检查公司登录或所选模型配置")
    route=hashlib.sha256(json.dumps([identity.get(k) for k in ("provider","model","protocol","baseURL")]).encode()).hexdigest()
    candidate=mapped_input(workspace,request,root).to_dict() if op=="classic_start" else None
    read_status(root)
    with closing(db_open(root)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        current=read(db)
        if current.get("status")=="running":raise ValueError("该项目已有正在运行的任务")
        if op=="classic_start":
            archive(db,current)
            current={"job":uuid4().hex,"input":candidate,"workspace":str(workspace),"mode":request.get("mode","both"),"scope":request.get("scope",""),"reviewMode":"full"}
        elif current.get("status") not in ("failed","stopped"):raise ValueError("当前没有可继续的任务")
        current["modelRoute"]=route
        current.update(status="running",started=time.time(),stop=False,message="正在启动",progress=0,total=0)
        write(db,current)
    packet={"root":str(root),"job":current["job"],"identity":identity,"resume":op=="classic_resume"}
    try:
        child=subprocess.Popen([sys.executable,"-I","-X","utf8",str(HERE/"classic.py")],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),cwd=HERE)
        try:child.stdin.write(json.dumps(packet).encode("utf8"))
        finally:child.stdin.close()
    except OSError:
        update(root,current["job"],status="failed",message="无法启动批处理引擎")
        raise
    return read_status(root)


if __name__=="__main__":
    worker(json.load(sys.stdin))
