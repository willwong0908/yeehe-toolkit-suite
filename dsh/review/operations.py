import json
import hashlib
import re
import shutil
import threading
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from engine import AgentPackets
from document_readers import JsonLinesReader, block_excerpt, excerpt, jsonl_page, manifest_preview, review_registry, validate_jsonl_map
from language_scope import declared_language_choice, language_key, scoped_table_mappings, selected
from translation_memory import search_tmx
import migration
from term_extractor_app.ai_review import learning_service as learning
from term_extractor_app.ai_review import learning_qa, review_service, session_store as store, workspace_service as planner
from term_extractor_app.ai_review.database import get_connection, init_db, utc_now
from term_extractor_app.ai_review.evidence_service import EvidenceIndex, attach_evidence_context
from term_extractor_app.ai_review.cache_service import get_batch_items
from term_extractor_app.ai_review.prompt_service import list_prompt_templates, get_prompt_template
from term_extractor_app.ai_review.prompt_service import save_prompt_template
from term_extractor_app.ai_review import memoq_service as memoq
from term_extractor_app.ai_review.memoq_references import main as memoq_references
from term_extractor_app.ai_review.readers import ExcelReader, DelimitedReader, physical_table_page
from term_extractor_app.ai_review.term_base_service import list_term_bases, upload_term_base, get_term_base, match_terms
from term_extractor_app.ai_review.workflow_service import start_session_review

FINAL = {"completed","completed_with_errors","failed"}
INTENSITY = {"轻": "仅检查确定的低级错误，如拼写、数字、标点、变量和 Tag。",
             "中": "检查低级错误，以及误译、漏译、多译和语义偏差。准确自然的表达差异无需报告。",
             "高": "在低错和语义审校基础上，指出具体且有意义的表达优化。区分质量错误和可选的润色建议。"}


def is_feedback_workbook(path):
    # Read only the workbook's sheet names; regular inputs can have millions of cells.
    try:
        with ZipFile(path) as archive, archive.open("xl/workbook.xml") as stream:
            sheet_tag = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheet"
            names = {el.get("name") for _, el in ElementTree.iterparse(stream) if el.tag == sheet_tag}
        return {"_review_meta", "审校结果"} <= names
    except (BadZipFile, KeyError, ElementTree.ParseError):
        return False


class ReviewProject:
    def __init__(self, workspace, dsh_id, key):
        self.workspace, self.dsh_id, self.key = workspace, dsh_id, key
        self.feedback_revision = 0
        init_db()
        self.engine = AgentPackets()
        self.engine.install()
        with get_connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS dsh_chat_inputs(file_id TEXT PRIMARY KEY, stamp TEXT, attachment_id TEXT);
                CREATE TABLE IF NOT EXISTS dsh_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS dsh_started(run_id TEXT PRIMARY KEY,mode TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS dsh_run_routes(run_id TEXT PRIMARY KEY,signature TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS dsh_managed_review_key_versions(run_id TEXT PRIMARY KEY,version INTEGER NOT NULL);
            """)
            current = db.execute("SELECT value FROM dsh_meta WHERE key='session'").fetchone()
        if current:
            self.sid = current[0]
        else:
            self.sid = store.create_session(title=workspace.name)["id"]
            with get_connection() as db:
                db.execute("INSERT INTO dsh_meta VALUES ('session',?)",(self.sid,))
        # The exclusive project lock guarantees that these rows have no owner
        # after a worker restart. A frozen route cannot resume without its worker.
        with get_connection() as db:
            db.execute("""UPDATE workspace_runs SET status='interrupted' WHERE session_id=? AND id IN (
                SELECT json_extract(b.metadata_json,'$.workspace_run_id') FROM review_tasks t
                JOIN file_batches b ON b.id=t.batch_id WHERE t.status IN ('pending','running','recovering'))""",(self.sid,))
            db.execute("""DELETE FROM dsh_started WHERE NOT EXISTS (SELECT 1 FROM file_batches b
                JOIN review_tasks t ON t.batch_id=b.id WHERE json_extract(b.metadata_json,'$.workspace_run_id')=dsh_started.run_id)""")
            db.execute("""DELETE FROM dsh_managed_review_key_versions WHERE NOT EXISTS (
                SELECT 1 FROM dsh_started WHERE dsh_started.run_id=dsh_managed_review_key_versions.run_id)""")
        review_service.recover_interrupted_review_tasks()

    def workspace_path(self, relative):
        path = Path(str(relative))
        if path.is_absolute() or path.anchor or ".." in path.parts:
            raise ValueError("请选择当前项目工作区中的相对路径")
        value = (self.workspace/path).resolve(strict=True)
        if not value.is_relative_to(self.workspace) or not value.is_file():
            raise ValueError("文件不在当前项目工作区")
        return value

    def task(self, task_id):
        with get_connection() as db:
            if not db.execute("SELECT 1 FROM review_tasks WHERE id=? AND session_id=?", (task_id,self.sid)).fetchone():
                raise ValueError("该报告不属于当前审校项目")
        return review_service.get_review_task(task_id)

    def result(self, task_id, result_id):
        self.task(task_id)
        row = review_service.get_review_result_detail(task_id,result_id)
        if not row:
            raise ValueError("找不到当前项目中的报告条目")
        return row

    def status(self):
        with get_connection() as db:
            rows = db.execute("""SELECT id,target_language,status,total_count,completed_count,failed_count,cached_count,output_path
                FROM review_tasks WHERE session_id=? ORDER BY created_at DESC,rowid DESC""",(self.sid,))
            tasks = []
            for row in rows:
                data = dict(row)
                data["exportable"] = bool(data.pop("output_path"))
                tasks.append(data)
            run = db.execute("""SELECT w.id,w.status, EXISTS(SELECT 1 FROM dsh_started d WHERE d.run_id=w.id) AS started
                FROM workspace_runs w WHERE w.session_id=? ORDER BY w.rowid DESC LIMIT 1""",(self.sid,)).fetchone()
        session = store.get_session(self.sid)
        return {"title":session["title"], "sourceLanguage":session["source_language"],"targetLanguages":session["target_languages"],
                "template":session["prompt_template_id"],"termBase":session["term_base_id"],
                "remoteBases":session["memoq_term_base_ids"],"tasks":tasks,"run":dict(run) if run else None,
                "questions":learning_qa.questions(self.sid),"memoryVersion":learning.memory_snapshot(self.sid)["version"]}

    def inspect(self, files, staged_name=None, physical=False, adapter_name=None, table_preview=True):
        if not isinstance(files,list) or not 1 <= len(files) <= 50:
            raise ValueError("请添加 1 至 50 个工作区文件")
        registry = review_registry()
        files = [self.workspace_path(f) for f in files] if staged_name is None else [Path(f) for f in files]
        result = []
        for path in files:
            filename = staged_name or path.name
            with path.open("rb") as stream:
                attachment = store.add_attachment_stream(self.sid,filename,stream,stored_filename=adapter_name)
            try:
                reader_name = adapter_name or filename
                hint = {"adapterName": adapter_name} if adapter_name else {}
                suffix = Path(reader_name).suffix.lower()
                if physical and suffix in ExcelReader.extensions + DelimitedReader.extensions:
                    content = physical_table_page(Path(attachment["stored_path"]), reader_name) if table_preview else {"previewPending": True}
                    kind = "excel" if suffix in ExcelReader.extensions else suffix[1:]
                    manifest = {"filename": filename, "file_type": kind, **hint, **content}
                    store.update_attachment(attachment["id"],status="ready",file_type=kind,manifest_json=manifest)
                    result.append({"attachmentId": attachment["id"], **manifest})
                    continue
                doc = registry.read(Path(attachment["stored_path"]),reader_name)
                doc.filename = filename
                manifest = {**manifest_preview(doc.to_manifest(sample_limit=6)), **hint}
                store.update_attachment(attachment["id"],status="ready",file_type=doc.file_type,manifest_json=manifest)
            except Exception:
                store.delete_pending_attachment(self.sid,attachment["id"])
                raise
            result.append({"attachmentId":attachment["id"],**manifest})
        return {"files":result}

    def attachment_preview(self, item):
        manifest = dict(item["manifest"])
        if manifest.pop("previewPending", False):
            name = manifest.get("adapterName") or item["original_filename"]
            manifest.update(physical_table_page(Path(item["stored_path"]), name))
            store.update_attachment(item["id"], manifest_json=manifest)
        return {"attachmentId": item["id"], **manifest_preview(manifest)}

    def prepare(self, args, resources):
        attachments = list(dict.fromkeys(args.get("attachments") or []))
        if len(attachments)>50 or not attachments and not str(args.get("text") or "").strip():
            raise ValueError("请先读取工作区文件或输入待审校文本")
        docs = {}
        for key in attachments:
            item = store.get_attachment(key)
            if not item or item["session_id"]!=self.sid or not Path(item["stored_path"]).is_file():
                raise ValueError("附件不属于此项目或原文已释放，请重新读取")
            layouts = None
            mapped = [m for m in args.get("mappings", []) if m.get("attachment_id") == key]
            reader_name = (item["manifest"] or {}).get("adapterName") or item["original_filename"]
            tabular = Path(reader_name).suffix.lower() in ExcelReader.extensions + DelimitedReader.extensions
            if tabular and (args.get("physical") or any("data_start_row" in m for m in mapped)):
                layouts = {}
                if not mapped:
                    raise ValueError("请先读取实际工作表，并提交正文起始行和原译列映射")
                for m in mapped:
                    sheet = m.get("scope")
                    layout = {k: m.get(k) for k in ("header_row", "data_start_row")}
                    if not sheet:
                        raise ValueError("映射缺少 scope。Excel 请填写实际工作表名，CSV 或 TSV 填 table。")
                    if sheet in layouts and layouts[sheet] != layout:
                        raise ValueError("请为每张表指定一致的正文起始行和表头行")
                    dest = m.get("target_column_index")
                    origin = m.get("source_column_index")
                    if type(dest) is not int or not 0 <= dest < 16384 or (
                        origin is not None and (type(origin) is not int or not 0 <= origin < 16384 or origin == dest)
                    ):
                        raise ValueError("请为每张待审表提供有效的原译列坐标")
                    layouts[sheet] = layout
            docs[key] = review_registry(layouts).read(Path(item["stored_path"]),reader_name)
            docs[key].filename = item["original_filename"]
            if docs[key].file_type == "jsonl":
                validate_jsonl_map(docs[key], mapped)
            if layouts:
                actual = {s["name"] for s in docs[key].structure["sheets"]} if docs[key].file_type == "excel" else {"table"}
                if not layouts.keys() <= actual:
                    raise ValueError("映射中的工作表不存在")
        existing = store.get_session(self.sid)
        source_choices = selected(resources.get("sourceLanguage"))
        source = ",".join(source_choices) or str(args.get("sourceLanguage") or resources.get("sourceLanguage") or existing["source_language"])
        candidates = [v.strip() for v in source.replace("，", ",").split(",") if v.strip()]
        source = candidates[0] if len(candidates) == 1 else "auto"
        target_choices = selected(resources.get("targetLanguage"))
        targets = target_choices or args.get("targetLanguages") or (["auto"] if resources.get("targetLanguage") else existing["target_languages"])
        template_id = args.get("template") or existing.get("prompt_template_id")
        remote_tbs = [r["id"] for r in json.loads(resources["remoteTB"])] if "remoteTB" in resources else existing.get("memoq_term_base_ids") or []
        get_prompt_template(template_id)
        tb = args.get("termBase",resources.get("tb") or existing.get("term_base_id")) or None
        if tb and not get_term_base(tb):
            file = self.workspace_path(tb)
            tb = upload_term_base(file.name,file.read_bytes())["id"]
        session = store.update_session(self.sid,source_language=source,target_languages_json=targets,
                                      prompt_template_id=template_id,term_base_id=tb,
                                      memoq_term_base_ids_json=args.get("remoteBases",remote_tbs))
        level = resources.get("reviewIntensity", "中")
        instruction = resources.get("reviewCustom", "") if level == "自定义" else INTENSITY.get(level, INTENSITY["中"])
        language_hint = ("候选源语为" + "、".join(candidates) + "。逐条按实际原文语种审校。") if len(candidates)>1 else ""
        requirements = "\n".join(filter(None,[instruction,language_hint, str(resources.get("style") or "").strip(),str(args.get("requirements") or "").strip()]))
        if len(requirements)>3000:
            raise ValueError("合并后的项目风格和本次要求超过 3000 字，请精简")
        proposals = args.get("mappings") or []
        selected_targets = {language_key(v):v for v in target_choices}
        selected_sources = {language_key(v):v for v in source_choices}
        raw = []
        handled = set()
        if any(m.get("attachment_id") not in docs for m in proposals):
            raise ValueError("映射缺少有效的附件")
        for key, doc in docs.items():
            proposed = [m for m in proposals if m["attachment_id"]==key]
            if doc.file_type in {"xliff", "gettext"}:
                file_source = doc.structure.get("source_language")
                file_target = doc.structure.get("target_language")
                wanted_targets = selected(",".join(targets))
                matched_target = declared_language_choice(file_target, wanted_targets) if file_target else None
                if wanted_targets and file_target and matched_target is None:
                    handled.add(key)
                    continue
                wanted_sources = selected(",".join(source_choices or candidates))
                if wanted_sources and file_source and source!="none" and not declared_language_choice(file_source, wanted_sources):
                    raise ValueError(f"{doc.filename} 中声明的原文语种与所选源语种不一致。")
                if matched_target:
                    proposed = [{**m,"language":matched_target} for m in proposed]
                if not proposed and (matched_target or doc.file_type == "gettext"):
                    label = matched_target or file_target or (wanted_targets[0] if len(wanted_targets) == 1 else "auto")
                    proposed = [{"attachment_id":key,"target_pointer":"*","language":label}]
            if target_choices and doc.file_type in {"excel","csv","tsv","psv"} and not any("data_start_row" in m for m in proposed):
                raw.extend(scoped_table_mappings(doc,key,proposed,source_choices,target_choices))
                handled.add(key)
            else:
                raw.extend(proposed)
                if proposed:
                    handled.add(key)
        if selected_targets:
            raw = [{**m,"language":selected_targets[language_key(m["language"])]}
                   for m in raw if language_key(m.get("language")) in selected_targets]
        if selected_sources:
            for m in raw:
                if m.get("source_language") not in (None,"","auto") and language_key(m["source_language"]) not in selected_sources:
                    raise ValueError("原文列语种与聊天框所选源语种不一致，请核对原文列映射。")
        auto_docs = {k:doc for k,doc in docs.items() if k not in handled}
        if raw:
            groups = defaultdict(lambda:defaultdict(list))
            for mapping in raw:
                if mapping.get("attachment_id") not in docs or not str(mapping.get("language") or "").strip():
                    raise ValueError("映射缺少有效的附件或译文语种")
                group_source = str(mapping.get("source_language") or source).strip() or source
                groups[group_source][mapping["language"]].append(mapping)
            combined = {}
            for group_source, targets_by_language in groups.items():
                proposed = {"source_language":group_source,"targets":[{"language":lang,"mappings":rows} for lang,rows in targets_by_language.items()]}
                plan = planner._plan_from_agent(self.sid,proposed,docs).to_dict()
                for target in plan["targets"]:
                    for unit in target["units"]:
                        unit["metadata"]["source_language"] = group_source
                        unit["metadata"]["target_language"] = target["language"]
                    group = combined.setdefault(target["language"],{**target,"units":[]})
                    group["units"].extend(target["units"])
            plan["source_language"] = source
            direct_text = str(args.get("text") or "")
            if auto_docs or direct_text.strip():
                auto_plan = planner._build_deterministic_plan(session, auto_docs, direct_text).to_dict()
                for target in auto_plan["targets"]:
                    combined.setdefault(target["language"], {**target, "units": []})["units"].extend(target["units"])
                for key in ("assumptions", "warnings"):
                    plan[key].extend(auto_plan[key])
            plan["targets"] = list(combined.values())
        else:
            plan = planner._build_deterministic_plan(session,auto_docs,str(args.get("text") or "")).to_dict()
        if not any(t["units"] for t in plan["targets"]):
            raise ValueError("所选语种没有可审校的非空译文，请核对工作表、语种和列映射")
        plan["dsh_language_scope"] = {"sources":source_choices, "targets":target_choices}
        plan["review_requirements"] = requirements
        tm = args.get("translationMemory",resources.get("tm"))
        if tm:
            file = self.workspace_path(tm)
            if file.suffix.lower()!=".tmx":
                raise ValueError("请选择工作区中的 TMX 记忆库")
            plan["dsh_tm"] = file.relative_to(self.workspace).as_posix()
            stat = file.stat()
            plan["tm_revision"] = [plan["dsh_tm"],stat.st_size,stat.st_mtime_ns]
        remote_tms = json.loads(resources.get("remoteTM") or "[]")
        if remote_tms:
            current = {r["id"]:r for r in memoq_references({"op":"catalog","kind":"tm"})}
            if any(r["id"] not in current or r["name"]!=current[r["id"]]["name"] for r in remote_tms):
                raise ValueError("选定的 memoQ 记忆库已更名或不可用，请重新选择")
            plan["remote_tms"] = [current[r["id"]] for r in remote_tms]
            plan["tm_revision"] = [plan.get("tm_revision"),[(r["id"],r["modified"]) for r in plan["remote_tms"]]]
        attach_evidence_context(plan,docs)
        run = store.create_workspace_run(self.sid,model=self.engine.identity.get("model","DSH"),
                                         input_signature="dsh/"+self.dsh_id,attachment_ids=attachments)
        store.update_workspace_run(run["id"],status="ready",plan=plan)
        if attachments:
            store.mark_attachments_sent(self.sid,attachments)
        planned = {language_key(t["language"]) for t in plan["targets"]} if target_choices else set()
        return {"runId":run["id"],"hasTM":bool(tm or remote_tms),
                "targetsWithoutRows":[name for name in target_choices if language_key(name) not in planned],
                "targets":[{"language":t["language"],"total":len(t["units"]),"samples":[
                excerpt({k:u.get(k) for k in ("source_file","pointer","source_text","target_text")},
                        ("source_text","target_text")) for u in t["units"][:2]]} for t in plan["targets"]]}


    def run_route(self):
        identity = self.engine.identity
        return {key: identity.get(key) for key in ("route", "model", "baseURL", "dedicated")}

    def uses_company_bridge(self, route):
        url = route["baseURL"] or ""
        return self.engine.identity.get("provider") == "yeehe-auto" and (
            url == "https://biz.iyeely.com:28480/model-relay/agent/v1"
            or re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/v1", url) is not None
        )

    @staticmethod
    def route_signature(route):
        return hashlib.sha256(json.dumps(route, sort_keys=True).encode()).hexdigest()

    def run_signature(self):
        route = self.run_route()
        if self.uses_company_bridge(route):
            route["baseURL"] = "https://biz.iyeely.com:28480/model-relay/agent/v1"
        return self.route_signature(route)

    def matches_run_signature(self, saved):
        if saved == self.run_signature():
            return True
        route = self.run_route()
        if not self.uses_company_bridge(route):
            return False
        # Older releases hashed the randomly assigned loopback port. Check
        # those old signatures with the exact same model and selection options.
        route["baseURL"] = None
        head, marker, tail = json.dumps(route, sort_keys=True).encode().partition(b'"baseURL": null')
        if not marker:
            return False
        prefix = head + b'"baseURL": "http://127.0.0.1:'
        suffix = b'/v1"' + tail
        return any(hashlib.sha256(prefix + str(port).encode() + suffix).hexdigest() == saved
                   for port in range(1, 65536))

    def uses_managed_review(self):
        return (self.engine.identity.get("route") or {}).get("provider") == "yeehe-managed"

    def resume_run(self, run_id):
        from term_extractor_app.ai_review.workflow_service import _monitor_session_tasks

        with self.engine.worker_finished, get_connection() as db:
            while True:
                db.execute("BEGIN IMMEDIATE")
                signature = db.execute("SELECT signature FROM dsh_run_routes WHERE run_id=?", (run_id,)).fetchone()
                if not signature or not self.matches_run_signature(signature[0]):
                    raise ValueError("当前模型与原任务不同，或旧任务缺少恢复记录。请重新发起审校。")
                links = [dict(row) for row in db.execute("""SELECT t.id AS task_id,t.target_language,t.status,t.failed_count
                    FROM review_tasks t JOIN file_batches b ON b.id=t.batch_id
                    WHERE t.session_id=? AND json_extract(b.metadata_json,'$.workspace_run_id')=?""", (self.sid, run_id))]
                if not links:
                    raise ValueError("此任务没有可恢复的审校记录。")
                pending = {link["task_id"] for link in links if link["status"] == "failed"
                           or (link["status"] == "completed_with_errors" and link["failed_count"] > 0)}
                if not pending or any(link["status"] in {"pending", "running", "recovering"} for link in links):
                    return {"runId":run_id,"tasks":self.run_tasks(run_id),"alreadyStarted":True}
                if self.uses_managed_review():
                    version = db.execute("SELECT version FROM dsh_managed_review_key_versions WHERE run_id=?",
                                         (run_id,)).fetchone()
                    if version is None or version[0] != 1:
                        # Previously dispatched batches used random identifiers. Their
                        # original gateway receipt cannot be matched from row IDs alone.
                        raise ValueError("旧版托管审校的计费回执待核对。已保留原任务和完成结果，未发送新的模型请求。请先核对原请求回执，不要重新提交。")
                if pending & self.engine.agent_identity.keys():
                    # The terminal status can be visible during export/cleanup. Release
                    # SQLite before waiting and recheck all task states after waking.
                    db.rollback()
                    if not self.engine.worker_finished.wait_for(
                        lambda: pending.isdisjoint(self.engine.agent_identity), timeout=10
                    ):
                        raise ValueError("原任务仍在停止，请稍后重新发送继续审校。")
                    continue
                break
            db.execute("UPDATE workspace_runs SET status='ready' WHERE id=? AND session_id=?", (run_id, self.sid))
            db.execute("UPDATE dsh_run_routes SET signature=? WHERE run_id=?", (self.run_signature(), run_id))
            db.executemany("UPDATE review_tasks SET status='pending',output_path='' WHERE id=?", [(task,) for task in pending])
            self.engine.run_identity[run_id] = dict(self.engine.identity)
            self.engine.expected_tasks[run_id] = pending
            self.engine.finished_tasks.pop(run_id, None)
            self.engine.forget_finished(run_id)
        for task in pending:
            threading.Thread(target=review_service._run_review_task, args=(task,), daemon=True).start()
        if pending:
            threading.Thread(target=_monitor_session_tasks, args=(self.sid, links), daemon=True).start()
        return {"runId":run_id,"tasks":self.run_tasks(run_id),"resumed":True}

    def start_run(self, run_id, mode, resources, *, resume=False):
        if mode not in ("agent","traditional"):
            raise ValueError("审校模式无效")
        if not self.engine.identity.get("key"):
            raise ValueError("当前模型缺少调用凭据，请检查公司登录或所选模型配置")
        with get_connection() as db:
            row=db.execute("""SELECT plan_json,status FROM workspace_runs WHERE session_id=?
                AND id=? AND id=(SELECT id FROM workspace_runs WHERE session_id=? ORDER BY rowid DESC LIMIT 1)""",(self.sid,run_id,self.sid)).fetchone()
            if not row:
                raise ValueError("请先核对当前项目的映射")
            interrupted = row["status"] == "interrupted"
            if interrupted and not resume:
                raise ValueError("这次审校已中断。用户要求继续时，使用原 runId 和 resume:true。")
            if row["status"] not in ("ready", "interrupted"):
                raise ValueError("当前审校映射尚未就绪。")
            prior = db.execute("SELECT mode FROM dsh_started WHERE run_id=?",(run_id,)).fetchone()
            if prior and not interrupted and (not resume or prior["mode"] != "agent"):
                return {"runId":run_id,"tasks":self.run_tasks(run_id),"alreadyStarted":True}
            scope = json.loads(row[0]).get("dsh_language_scope", {"sources":[],"targets":[]})
            if scope != {"sources":selected(resources.get("sourceLanguage")),"targets":selected(resources.get("targetLanguage"))}:
                raise ValueError("预览后聊天框语种已改变，请按当前语种重新生成审校映射。")
            previous=db.execute("""SELECT DISTINCT d.run_id,d.mode FROM review_tasks t JOIN file_batches b ON b.id=t.batch_id
                JOIN dsh_started d ON d.run_id=json_extract(b.metadata_json,'$.workspace_run_id')
                WHERE t.session_id=? AND d.run_id!=? AND t.status IN ('running','pending','recovering')""",(self.sid,run_id)).fetchall()
        if interrupted or (prior and resume):
            if not prior or prior["mode"] != "agent" or mode != "agent":
                raise ValueError("只有已启动的 Agent 审校支持恢复。")
            return self.resume_run(run_id)
        if any(r["mode"]!="agent" for r in previous):
            raise ValueError("传统审校正在运行，请等当前任务结束。")
        for r in previous:
            self.interrupt_run(r["run_id"], "已由新的审校任务接替。")
        with get_connection() as db:
            db.execute("INSERT INTO dsh_started VALUES (?,?)",(run_id,mode))
            db.execute("INSERT OR REPLACE INTO dsh_run_routes VALUES (?,?)",(run_id,self.run_signature()))
            if mode == "agent" and self.uses_managed_review():
                db.execute("INSERT INTO dsh_managed_review_key_versions VALUES (?,1)", (run_id,))
        # One model/key snapshot is shared by all target languages for this run.
        with self.engine.lock:
            self.engine.run_identity[run_id] = dict(self.engine.identity)
        self.engine.context.creating_agent = mode == "agent"
        try:
            tasks = start_session_review(self.sid,run_id)
        except Exception:
            partial = self.run_tasks(run_id)
            if partial:
                with self.engine.lock:
                    self.engine.expected_tasks[run_id] = {task["task_id"] for task in partial}
                    self.engine.forget_finished(run_id)
                if mode=="agent":
                    self.interrupt_run(run_id,"启动多语种审校未完成，已停止本次已启动的任务。")
            else:
                with self.engine.lock:
                    self.engine.run_identity.pop(run_id, None)
                with get_connection() as db:
                    db.execute("DELETE FROM dsh_started WHERE run_id=?",(run_id,))
                    db.execute("DELETE FROM dsh_run_routes WHERE run_id=?",(run_id,))
                    db.execute("DELETE FROM dsh_managed_review_key_versions WHERE run_id=?", (run_id,))
            raise
        finally:
            self.engine.context.creating_agent = False
        with self.engine.lock:
            self.engine.expected_tasks[run_id] = {task["task_id"] for task in tasks}
            self.engine.forget_finished(run_id)
        return {"runId":run_id,"tasks":tasks}

    def interrupt_run(self, run_id, reason="审校已中断，可重新发起。"):
        with self.engine.lock, get_connection() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("""SELECT w.status,d.mode FROM workspace_runs w LEFT JOIN dsh_started d ON d.run_id=w.id
                WHERE w.id=? AND w.session_id=?""",(run_id,self.sid)).fetchone()
            if not run or run["mode"]!="agent":
                raise ValueError("找不到此项目已启动的 Agent 审校。")
            ids = [r[0] for r in db.execute("""SELECT t.id FROM review_tasks t JOIN file_batches b ON b.id=t.batch_id
                WHERE t.session_id=? AND json_extract(b.metadata_json,'$.workspace_run_id')=?
                AND t.status IN ('pending','running','recovering')""",(self.sid,run_id))]
            if ids:
                now = utc_now()
                db.execute("UPDATE workspace_runs SET status='interrupted' WHERE id=?",(run_id,))
                for task_id in ids:
                    db.execute("UPDATE review_tasks SET status='failed',updated_at=? WHERE id=?",(now,task_id))
                    db.execute("""UPDATE review_request_states SET status='failed',updated_at=? WHERE task_id=?
                        AND status NOT IN ('failed','completed')""",(now,task_id))
                db.commit()
                self.engine.cancelled.update(ids)
                for task_id in ids:
                    active = self.engine.active_loops.get(task_id)
                    if active:
                        loop,task=active
                        loop.call_soon_threadsafe(task.cancel)
        for task_id in ids:
            review_service._add_log(task_id,"warning",reason)
            review_service.monitor_task_finished(task_id,status="中断",error_category="interrupted")
        return {"runId":run_id,"state":"interrupted" if ids or run["status"]=="interrupted" else "finished",
                "interruptedCount":len(ids)}

    def run_tasks(self, run_id):
        with get_connection() as db:
            return [dict(r) for r in db.execute("""SELECT t.id AS task_id,t.target_language FROM review_tasks t
                JOIN file_batches b ON b.id=t.batch_id WHERE t.session_id=? AND
                json_extract(b.metadata_json,'$.workspace_run_id')=?""",(self.sid,run_id))]

    def report(self, task_id, offset, limit, kind="all", *, summary_only=False):
        task = self.task(task_id)
        offset,limit = max(0,int(offset)), max(1,min(100,int(limit)))
        with get_connection() as db:
            condition = """CASE WHEN r.status='failed' OR r.has_issue IS NULL THEN 'failed'
                WHEN r.has_issue THEN 'issue' ELSE 'clean' END"""
            source = """FROM review_resolved_results r JOIN file_items i ON i.id=r.item_id WHERE r.task_id=?"""
            counts = {r[0]:r[1] for r in db.execute(f"SELECT {condition} AS kind,COUNT(*) {source} GROUP BY kind",(task_id,))}
            total = sum(counts.values())
            if summary_only:
                return {"taskId":task_id,"status":task["status"],
                        "expected":task["total_count"],"processed":task["completed_count"],"counts":counts}
            filtered = total if kind == "all" else counts.get(kind, 0)
            args = [task_id]
            if kind == "ignored":
                source += " AND r.feedback_decision='disagree'"
                filtered = db.execute("SELECT count(*) " + source,args).fetchone()[0]
            elif kind != "all":
                source += f" AND ({condition})=?"
                args.append(kind)
            rows = db.execute(f"""SELECT r.id,{condition} AS kind {source}
                ORDER BY CASE kind WHEN 'issue' THEN 0 WHEN 'failed' THEN 1 ELSE 2 END,
                i.item_order,r.id LIMIT ? OFFSET ?""",(*args,limit,offset)).fetchall()
        return {"id":task_id,"counts":counts,"total":total,"filteredTotal":filtered,"offset":offset,
                "processed":task["completed_count"],"expected":task["total_count"],"status":task["status"],
                "rows":[{**self.result(task_id,r["id"]),"kind":r["kind"]} for r in rows]}

    def evidence(self, args):
        row = self.result(args["taskId"],args["resultId"])
        task = self.task(args["taskId"])
        items = get_batch_items(task["batch_id"])
        with get_connection() as db:
            terms = {r["item_id"]:json.loads(r["raw_result_json"] or "{}").get("_term_reference",[])
                     for r in db.execute("SELECT item_id,raw_result_json FROM review_results WHERE task_id=?",(task["id"],))}
        for item in items:
            item["term_pairs"] = terms.get(item["id"],[])
        index = EvidenceIndex(items,task["config"])
        result,_ = index.lookup(index.by_id[row["item_id"]],{"kind":args.get("kind","neighbors"),"query":args.get("query","")})
        return result

    def export(self, task_id):
        from term_extractor_app.ai_review.config import OUTPUTS_DIR
        from term_extractor_app.ai_review.output_service import generate_review_excel
        task = self.task(task_id)
        if task["status"] not in FINAL or not task["completed_count"]:
            raise ValueError("请在审校有结果后导出")
        src = Path(task.get("output_path") or "")
        old_verdict = True
        if src.is_file() and src.resolve().is_relative_to(OUTPUTS_DIR.resolve()):
            from openpyxl import load_workbook
            try:
                book = load_workbook(src, read_only=True)
                try:
                    old_verdict = book.active["F1"].value == "是否有问题"
                finally:
                    book.close()
            except (OSError, BadZipFile, ValueError):
                pass
        if old_verdict:
            src = generate_review_excel(task_id)
            review_service._update_task(task_id, output_path=str(src))
        dest = (self.workspace/"译禾输出"/"AI审校"/self.key[:12]/src.name).resolve()
        if not dest.is_relative_to(self.workspace):
            raise ValueError("导出目录超出当前工作区")
        dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists():
            import tempfile, os
            with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as draft:
                name = Path(draft.name)
            try:
                shutil.copyfile(src,name)
                os.replace(name,dest)
            finally:
                name.unlink(missing_ok=True)
        return {"outputFile":dest.relative_to(self.workspace).as_posix()}

    def call(self, op, a, resources):
        if op == "finishSummary":
            reports = []
            for task in self.run_tasks(a["runId"]):
                task_id = task["task_id"]
                item = self.report(task_id, 0, 0, summary_only=True)
                item["language"] = task["target_language"]
                if a.get("exportFiles") and item["processed"]:
                    try:
                        item.update(self.export(task_id))
                    except (OSError, ValueError) as exc:
                        item["exportError"] = str(exc)
                reports.append(item)
            return {"reports":reports}
        if op == "status":
            current = self.status()
            if resources.get("sourceLanguage"):
                selected = resources["sourceLanguage"].split(",")
                current.update(sourceLanguage=selected[0] if len(selected)==1 else "auto",sourceLanguages=selected)
            if resources.get("targetLanguage"):
                current["targetLanguages"] = resources["targetLanguage"].split(",")
            return current
        if op == "isBusy":
            with get_connection() as db:
                row = db.execute("""SELECT 1 FROM review_tasks WHERE status IN ('pending','running','recovering')
                    UNION ALL SELECT 1 FROM review_learning_events WHERE status IN ('running','queued') LIMIT 1""").fetchone()
            return {"busy":bool(row)}
        if op == "inspectStaged":
            if a.get("detectFeedback") and a["name"].lower().endswith(".xlsx") and is_feedback_workbook(a["path"]):
                return {"kind":"feedbackWorkbook","filename":a["name"]}
            chat_id = a.get("chatFileId")
            if not chat_id:
                return self.inspect([a["path"]], a["name"], physical=a.get("physical", False), adapter_name=a.get("adapterName"))
            if a.get("originalVersion"):
                stamp = json.dumps([a["name"], a["originalVersion"]])
            else:
                stat = Path(a["path"]).stat()
                stamp = json.dumps([a["path"], a["name"], stat.st_size, stat.st_mtime_ns])
            with get_connection() as db:
                row = db.execute("SELECT attachment_id FROM dsh_chat_inputs WHERE file_id=? AND stamp=?", (chat_id,stamp)).fetchone()
            if row:
                item = store.get_attachment(row[0])
                if item and item["session_id"] == self.sid and Path(item["stored_path"]).is_file():
                    if not a.get("tablePreview", True):
                        return {"files":[{"attachmentId": row[0]}]}
                    return {"files":[self.attachment_preview(item)]}
            if a.get("onlyCached"):
                return {"files":[]}
            result = self.inspect([a["path"]], a["name"], physical=True, adapter_name=a.get("adapterName"),
                                  table_preview=a.get("tablePreview", True))
            with get_connection() as db:
                db.execute("INSERT OR REPLACE INTO dsh_chat_inputs VALUES (?,?,?)",(chat_id,stamp,result["files"][0]["attachmentId"]))
            return result
        if op == "pendingFiles":
            # Listing a reopened project must not fetch manifests or workbook bytes.
            with get_connection() as db:
                rows=db.execute("""SELECT id AS attachmentId,original_filename AS filename FROM review_attachments
                    WHERE session_id=? AND sent_at IS NULL ORDER BY rowid DESC LIMIT 50""",(self.sid,))
                return {"files":[dict(row) for row in rows]}
        if op in ("resumeAttachment","removeAttachment"):
            with get_connection() as db:
                row=db.execute("SELECT sent_at FROM review_attachments WHERE id=? AND session_id=?",(a["id"],self.sid)).fetchone()
            if not row:
                if op=="removeAttachment":
                    return {"removed":True}
                raise ValueError("找不到这个项目的待审校文件")
            if op=="removeAttachment":
                if not row["sent_at"]:
                    store.delete_pending_attachment(self.sid,a["id"])
                return {"removed":True}
            item=store.get_attachment(a["id"])
            if item["sent_at"] or not item["manifest"] or not Path(item["stored_path"]).is_file():
                raise ValueError("此附件已使用或未完整读取，请重新选择文件")
            return self.attachment_preview(item)
        if op == "readRows":
            item = store.get_attachment(a["attachmentId"])
            if not item or item["session_id"] != self.sid:
                raise ValueError("附件不属于当前项目")
            reader_name = (item["manifest"] or {}).get("adapterName") or item["original_filename"]
            ext = Path(reader_name).suffix.lower()
            if ext not in ExcelReader.extensions + DelimitedReader.extensions + JsonLinesReader.extensions:
                if a.get("sheet"):
                    raise ValueError("此文件按段落读取，请省略工作表名")
                doc = review_registry().read(Path(item["stored_path"]),reader_name)
                offset = max(0, int(a.get("offset", 0)))
                limit = min(20, max(1, int(a.get("limit", 8))))
                text_offset = max(0, int(a.get("textOffset", 0)))
                return {"filename":item["original_filename"],"total":len(doc.blocks),
                        "blocks":[block_excerpt(b.to_dict(),text_offset) for b in doc.blocks[offset:offset+limit]],
                        "nextOffset":offset+limit if offset+limit<len(doc.blocks) else None}
            if ext in JsonLinesReader.extensions:
                return jsonl_page(Path(item["stored_path"]), reader_name, a.get("sheet"),
                                  a.get("offset", 0), a.get("limit", 20))
            # Existing callers that omit view keep full physical rows.
            return physical_table_page(Path(item["stored_path"]), reader_name, a.get("sheet"),
                                       a.get("offset", 0), a.get("limit", 20),
                                       view=a.get("view") or "rows",
                                       column_offset=a.get("columnOffset", 0),
                                       cell_offset=a.get("cellOffset", 0))
        if op == "inspect":
            if a.get("detectFeedback"):
                for filename in a["files"]:
                    if Path(filename).suffix.lower() == ".xlsx" and is_feedback_workbook(self.workspace_path(filename)):
                        return {"kind": "feedbackWorkbook", "filename": filename}
            return self.inspect(a["files"], physical=a.get("physical", False), table_preview=a.get("tablePreview", True))
        if op == "prepare":
            return self.prepare(a,resources)
        if op == "lookupTM":
            with get_connection() as db:
                row = db.execute("""SELECT json_extract(plan_json,'$.dsh_tm'),json_extract(plan_json,'$.tm_revision'),
                    json_extract(plan_json,'$.remote_tms') FROM workspace_runs WHERE id=? AND session_id=?""",(a["runId"],self.sid)).fetchone()
            if not row:
                raise ValueError("未找到本项目的审校任务")
            hits,errors = [],[]
            if row[0]:
                file = self.workspace_path(row[0])
                stat = file.stat()
                revision = json.loads(row[1]) if row[1] else None
                if row[2] and revision:
                    revision = revision[0]
                if revision and revision != [row[0],stat.st_size,stat.st_mtime_ns]:
                    raise ValueError("任务启动后记忆库文件已更改，请重新确认审校范围")
                hits = search_tmx(file,a["query"],a["sourceLanguage"],a["targetLanguage"])
            if row[2]:
                result = memoq_references({"op":"lookup","texts":[a["query"]],"selected":{"tm":json.loads(row[2])},
                    "source":memoq._language_code(a["sourceLanguage"]),"target":memoq._language_code(a["targetLanguage"])})
                for group in result["rows"][0]["tm"]:
                    hits.extend({**hit,"library":group["library"]} for hit in group["hits"][:8])
                errors = result["errors"]
            return {"hits":hits, "errors":errors, "configured":bool(row[0] or row[2])}
        if op == "resourceCatalog":
            return memoq_references({"op":"catalog","kind":a["kind"]})
        if op == "start":
            return self.start_run(a["runId"],a["mode"],resources,resume=a.get("resume") is True)
        if op == "interruptRun":
            return self.interrupt_run(a["runId"])
        if op == "next":
            with get_connection() as db:
                latest = db.execute("SELECT id,status FROM workspace_runs WHERE session_id=? ORDER BY rowid DESC LIMIT 1",(self.sid,)).fetchone()
                if not latest:
                    raise ValueError("此项目尚无审校方案，请先准备审校任务。")
                run_id = a.get("runId") or latest["id"]
                if run_id != latest["id"]:
                    return {"state":"superseded","runId":run_id,"currentRunId":latest["id"]}
                if latest["status"]=="interrupted":
                    return {"state":"interrupted","runId":run_id}
                rows = db.execute("""SELECT t.id,t.status,t.target_language,t.total_count,t.completed_count,t.failed_count,
                        t.cached_count,t.output_path!='' AS exportable FROM review_tasks t
                        JOIN file_batches b ON b.id=t.batch_id WHERE t.session_id=? AND
                        json_extract(b.metadata_json,'$.workspace_run_id')=?""",(self.sid,run_id)).fetchall()
            if not rows:
                return {"state":"not_started","runId":run_id}
            active_tasks = [dict(r) for r in rows]
            result = self.engine.next({t["id"] for t in active_tasks}, a.get("inFlight", ()))
            result["runId"] = run_id
            result["progress"] = {"done":sum(t["completed_count"] for t in active_tasks),
                                  "total":sum(t["total_count"] for t in active_tasks)}
            if result["state"] == "waiting":
                result["tasks"] = active_tasks
            elif result.get("route"):
                with get_connection() as db:
                    meta = db.execute("""SELECT w.id AS runId, json_extract(t.config_json,'$.source_language') AS sourceLanguage,
                        t.target_language AS targetLanguage,
                        (coalesce(json_extract(w.plan_json,'$.dsh_tm'),'')!='' OR coalesce(json_array_length(w.plan_json,'$.remote_tms'),0)>0) AS hasTM
                        FROM review_tasks t JOIN file_batches b ON b.id=t.batch_id
                        JOIN workspace_runs w ON w.id=json_extract(b.metadata_json,'$.workspace_run_id')
                        WHERE t.id=? AND w.session_id=?""",(result["taskId"],self.sid)).fetchone()
                if meta:
                    result.update(dict(meta))
            return result
        if op in ("submit","submitExecution"):
            return self.engine.answer(a["packetId"],a["response"],op=="submitExecution")
        if op == "failExecution":
            self.engine.fail_execution(a["packetId"], a.get("reason"))
            return {"failed":True}
        if op == "report":
            return self.report(a["taskId"],a.get("offset",0),a.get("limit",20),a.get("kind","all"))
        if op == "anchor":
            return self.result(a["taskId"],a["resultId"])
        if op == "evidence":
            return self.evidence(a)
        if op == "ignore":
            self.result(a["taskId"],a["resultId"])
            res = learning.submit_feedback(self.sid, a["taskId"], [
                {"result_id": a["resultId"], "decision": "disagree", "reason": str(a.get("reason") or "")}
            ], quiet=True)
            self.feedback_revision += res["changed"]
            return {"changed":res["changed"],"caseOnly":res["case_only"],"learningSubmitted":bool(res["event_id"]),
                    "learningEnabled":learning.options()["learning_enabled"],"exportWarning":res["export_error"],
                    "questions":learning_qa.questions(self.sid)}
        if op in ("feedbackFile", "importFeedback"):
            path = self.workspace_path(a["file"]) if op == "feedbackFile" else Path(a["path"])
            with path.open("rb") as stream:
                res = learning.import_feedback(self.sid, stream, quiet=True)
            self.feedback_revision += res["changed"]
            return {"changed":res["changed"], "caseOnly":res["case_only"], "learningSubmitted":bool(res["event_id"]),
                    "learningEnabled":learning.options()["learning_enabled"], "exportWarning":res["export_error"]}
        if op == "memory":
            info = learning.learning_status(self.sid)
            snapshot = learning.memory_snapshot(self.sid)
            with get_connection() as db:
                history = [dict(r) for r in db.execute(
                    "SELECT version, reason, created_at FROM review_memory_history WHERE session_id=? AND version<? ORDER BY version DESC",
                    (self.sid,snapshot["version"]))]
            return {**snapshot,"questions":info["questions"],"events":info["events"],"options":learning.options(),"history":history}
        if op == "learningActivity":
            task_id = a.get("taskId")
            activity = {"questions":learning_qa.questions(self.sid,task_id),"enabled":learning.options()["learning_enabled"],
                        "feedbackRevision":self.feedback_revision}
            if task_id:
                with get_connection() as db:
                    latest = db.execute("""SELECT status,error,id FROM review_learning_events
                        WHERE session_id=? AND task_id=? AND status!='superseded'
                        ORDER BY created_at DESC,rowid DESC LIMIT 1""",(self.sid,task_id)).fetchone()
                    version = db.execute("SELECT version FROM review_memory WHERE session_id=?",(self.sid,)).fetchone()
                activity.update(latest=dict(latest) if latest else None,version=version[0] if version else 0)
            return activity
        if op == "memoryRevision":
            with get_connection() as db:
                version = int(a["version"])
                row = db.execute("SELECT rules_json,reason FROM review_memory_history WHERE session_id=? AND version=?",
                                 (self.sid,version)).fetchone()
                if not row:
                    raise ValueError("未找到此项目的历史规范")
                rules = json.loads(row[0])
                if row['reason'].startswith("自动整理前"):
                    next_row = db.execute("""SELECT rules_json FROM review_memory_history WHERE session_id=? AND version=?
                        UNION ALL SELECT rules_json FROM review_memory WHERE session_id=? AND version=? LIMIT 1""",
                        (self.sid,version+1,self.sid,version+1)).fetchone()
                    if next_row:
                        from term_extractor_app.ai_review.rule_compaction import model_rule
                        old = {r['id']:model_rule(r) for r in rules}
                        new = {r['id']:model_rule(r) for r in json.loads(next_row[0])}
                        return {"rules":rules,"comparison":{"before":[r for i,r in old.items() if r!=new.get(i)],
                                                            "after":[r for i,r in new.items() if r!=old.get(i)]}}
            return {"rules":rules}
        if op == "retryLearning":
            learning.retry_learning(self.sid,a["eventId"])
            return {"submitted":True}
        if op == "editMemory":
            return learning.update_memory(self.sid,int(a["version"]),a["edits"])
        if op == "restoreMemory":
            return learning_qa.restore_previous(self.sid,int(a["version"]))
        if op == "answerLearning":
            return learning_qa.answer(self.sid,a["questionId"],option=a.get("option"),text=a.get("text",""))
        if op == "options":
            return learning.save_options(a["options"])
        if op == "resources":
            return {"templates":list_prompt_templates(),"termBases":[{"id":t["id"],"name":t["filename"]} for t in list_term_bases()]}
        if op == "saveTemplate":
            fields = {k:str(a.get(k) or "").strip() for k in ("name","system_prompt","user_prompt","forbidden_words_text")}
            if not all(fields[k] for k in ("name","system_prompt","user_prompt")):
                raise ValueError("请填写名称、系统提示词和用户提示词")
            result = save_prompt_template(template_id=a.get("id") or None,**fields)
            store.update_session(self.sid,prompt_template_id=result["id"])
            return result
        if op == "projectMemoQ":
            return memoq.credential_status()
        if op == "projectMemoQLogin":
            credentials = {"username":str(a.get("username") or "").strip(),"password":str(a.get("password") or ""),
                           "base_url":memoq.DEFAULT_BASE_URL}
            client = memoq.MemoQClient(credentials)
            try:
                client.login()
            finally:
                client.close()
            memoq.save_credentials(**credentials)
            return memoq.credential_status()
        if op == "projectMemoQLogout":
            memoq.clear_credentials()
            store.update_session(self.sid,memoq_term_base_ids_json=[])
            return {"bound":False}
        if op == "listRemoteBases":
            return {"bases":memoq.list_termbases()}
        if op == "setRemoteBases":
            ids = a.get("ids")
            if not isinstance(ids,list) or not all(isinstance(k,str) for k in ids):
                raise ValueError("请选择有效的项目术语库")
            if ids and not set(ids).issubset({b["id"] for b in memoq.list_termbases()}):
                raise ValueError("部分术语库已不可见，请重新选择")
            session = store.update_session(self.sid,memoq_term_base_ids_json=list(dict.fromkeys(ids)))
            return {"ids":session["memoq_term_base_ids"]}
        if op == "legacyRuleSources":
            return {"sessions":migration.rule_sources(self.workspace,a.get("directory"))}
        if op == "legacyRules":
            return migration.read_rules(a["directory"],a["oldSessionId"])
        if op == "importLegacyRules":
            return migration.import_rules(a["directory"],a["oldSessionId"],self.sid,a.get("ids"),a.get("sourceVersion"))
        if op == "legacyDiscover":
            with get_connection() as db:
                allowed = migration.can_import_history(db)
            return {"sessions":migration.discover(self.workspace) if allowed else [],"canMigrate":allowed}
        if op == "legacyList":
            sessions = migration.candidates(a["directory"])
            return {"sessions":[{**s,"directory":str(migration.legacy_path(a["directory"]))} for s in sessions]}
        if op == "legacyImport":
            self.sid = migration.import_project(a["directory"],a["oldSessionId"],self.sid)
            migration.remember(a["directory"])
            return self.status()
        if op == "export":
            return self.export(a["taskId"])
        raise ValueError("未知审校操作")

