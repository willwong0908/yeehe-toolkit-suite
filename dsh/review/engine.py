"""Bind the existing review engine to this project's DSH model and agent turns."""
import asyncio
import copy
import hashlib
import json
import threading
import time
from functools import partial
from pathlib import Path
from packet_recovery import recover_review_rows
from term_extractor_app.ai_review import review_service, shared_provider
from term_extractor_app.ai_review.database import get_connection
from term_extractor_app.models import LLMResponse, ProviderSettings
from term_extractor_app.dsh_provider import DshBatchAdapter, DshProviderSettings
from term_extractor_app.providers import ProviderRegistry


def install_run_cleanup():
    from term_extractor_app.ai_review import session_store, workflow_service
    from term_extractor_app.ai_review.config import UPLOADS_DIR
    original_monitor = workflow_service._monitor_session_tasks
    context = threading.local()

    def watch(session_id, links):
        context.task = links[0]["task_id"]
        return original_monitor(session_id,links)

    # The legacy observer is session-wide. A superseded run must not mark
    # the new foreground review finished or post completion in its chat.
    def current_observer(fn):
        def wrapped(session_id, *args, **kwargs):
            task_id = getattr(context, "task", None)
            if task_id:
                with get_connection() as db:
                    visible = db.execute("""SELECT 1 FROM review_tasks t JOIN file_batches b ON b.id=t.batch_id
                        WHERE t.id=? AND json_extract(b.metadata_json,'$.workspace_run_id')=(
                            SELECT id FROM workspace_runs WHERE session_id=? ORDER BY rowid DESC LIMIT 1)
                        AND EXISTS(SELECT 1 FROM workspace_runs w WHERE w.id=json_extract(b.metadata_json,'$.workspace_run_id')
                                   AND w.status!='interrupted')""",(task_id,session_id)).fetchone()
                if not visible:
                    return
            return fn(session_id, *args, **kwargs)
        return wrapped

    for name in ("update_session", "add_message", "emit_event"):
        setattr(workflow_service, name, current_observer(getattr(workflow_service,name)))

    def compact(session_id):
        # Old observers can finish after the next import. Compact only their own
        # run, retaining raw verification evidence for reports and anchored follow-ups.
        remove = []
        with get_connection() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("""SELECT w.* FROM workspace_runs w JOIN file_batches b
                ON json_extract(b.metadata_json,'$.workspace_run_id')=w.id
                JOIN review_tasks t ON t.batch_id=b.id WHERE w.session_id=? AND t.id=?""",
                (session_id,context.task)).fetchone()
            if not run:
                return {}
            tasks = db.execute("""SELECT status,output_path FROM review_tasks t JOIN file_batches b ON t.batch_id=b.id
                WHERE json_extract(b.metadata_json,'$.workspace_run_id')=?""",(run["id"],)).fetchall()
            if not tasks or any(t["status"] not in {"completed","completed_with_errors","failed"} for t in tasks) or not any(t["output_path"] for t in tasks):
                return {}
            original = json.loads(run["plan_json"])
            plan = session_store._compact_workspace_plan(original)
            plan.update({k:original[k] for k in ("dsh_tm","tm_revision","remote_tms") if k in original})
            db.execute("UPDATE workspace_runs SET plan_json=? WHERE id=?",(json.dumps(plan,ensure_ascii=False),run["id"]))
            for aid in json.loads(run["attachment_ids_json"]):
                still_needed = db.execute("""SELECT 1 FROM workspace_runs w,json_each(w.attachment_ids_json) a
                    WHERE w.id!=? AND a.value=? AND NOT EXISTS (SELECT 1 FROM dsh_started d WHERE d.run_id=w.id) LIMIT 1""",
                    (run["id"],aid)).fetchone()
                if still_needed:
                    continue
                a = db.execute("SELECT stored_path,manifest_json FROM review_attachments WHERE id=? AND session_id=?",(aid,session_id)).fetchone()
                if a and a["stored_path"]:
                    path = Path(a["stored_path"]).resolve()
                    if path.parent == UPLOADS_DIR.resolve():
                        manifest = session_store._compact_attachment_manifest(json.loads(a["manifest_json"] or "{}"))
                        db.execute("UPDATE review_attachments SET stored_path='',manifest_json=? WHERE id=?",
                                   (json.dumps(manifest,ensure_ascii=False),aid))
                        remove.append(path)
        for path in remove:
            path.unlink(missing_ok=True)
        return {"released_attachment_count":len(remove)}

    workflow_service._monitor_session_tasks = watch
    workflow_service.release_completed_session_cache = compact


class AgentPackets:
    def __init__(self):
        self.pending = {}
        self.done = {}
        self.lock = threading.Lock()
        self.worker_finished = threading.Condition(self.lock)
        self.context = threading.local()
        self.identity = {}
        self.run_identity = {}
        self.agent_identity = {}
        self.expected_tasks = {}
        self.finished_tasks = {}
        self.cancelled = set()
        self.active_loops = {}

    def configure(self, model):
        if model:
            self.identity = dict(model)

    def install(self):
        install_run_cleanup()
        original_task = review_service._run_review_task
        original_provider = ProviderRegistry.create_adapter
        legacy_signature = review_service._prompt_signature
        def signature(*args, **kwargs):
            digest = legacy_signature(*args, **kwargs)
            if not getattr(self.context, "agent_task", ""):
                return digest
            identity = self.context.identity
            route = identity.get("route") or {"provider":"deepseek-official","model":identity.get("model")}
            route_key = hashlib.sha256(json.dumps(route,sort_keys=True).encode()).hexdigest()
            return "dsh-review-agent-v2:" + route_key + ":" + digest
        review_service._prompt_signature = signature
        pool = self

        def provider_settings(api_key_override=None):
            identity = getattr(self.context, "identity", None) or self.identity
            model = identity.get("model") if getattr(self.context,"agent_task","") else identity.get("learningModel",identity.get("model"))
            model = model or "deepseek-v4-flash"
            settings = DshProviderSettings if identity.get("protocol") else ProviderSettings
            traditional_batch = bool(getattr(self.context, "review_run", None) and not getattr(self.context, "agent_task", ""))
            budget = identity.get("maxTokens")
            return "DeepSeek", settings(
                model=model, api_key=identity.get("key", "") if api_key_override is None else api_key_override,
                base_url=identity.get("baseURL") or "https://api.deepseek.com", timeout_seconds=600 if traditional_batch else 120,
                max_concurrency=4, disable_system_proxy=False,
                **({"protocol":identity["protocol"], "max_output_tokens":budget, "max_tokens_field":identity.get("maxTokensField"),
                    "review_run_id":getattr(self.context,"review_run",None)
                    if not getattr(self.context,"agent_task","") and identity.get("provider")=="yeehe-auto" else None} if identity.get("protocol") else {}),
            )

        shared_provider._load_provider_settings = provider_settings
        original_settings = shared_provider.get_shared_ai_settings
        def settings():
            value = original_settings()
            if getattr(self.context, "agent_task", "") or getattr(self.context, "creating_agent", False):
                value.update(max_concurrency=4, max_items_per_request=30, max_chars_per_request=6000)
            if getattr(self.context, "agent_task", "") and self.context.identity.get("route"):
                value["routed_agent_review"] = True
            return value
        review_service.get_shared_ai_settings = settings

        original_packages = review_service._run_review_packages
        original_update = review_service._update_task

        def update(task_id, **fields):
            if not getattr(self.context, "agent_task", None):
                return original_update(task_id, **fields)
            with self.lock:
                if task_id in self.cancelled:
                    raise asyncio.CancelledError()
                return original_update(task_id, **fields)
        review_service._update_task = update

        async def packages(*args, **kwargs):
            task_id = getattr(self.context, "agent_task", None)
            if not task_id:
                return await original_packages(*args, **kwargs)
            with self.lock:
                if task_id in self.cancelled:
                    raise asyncio.CancelledError()
                self.active_loops[task_id] = (asyncio.get_running_loop(), asyncio.current_task())
            try:
                return await original_packages(*args, **kwargs)
            finally:
                with self.lock:
                    self.active_loops.pop(task_id, None)
        review_service._run_review_packages = packages

        def run(task_id):
            with get_connection() as db:
                row = db.execute("""SELECT d.mode,d.run_id FROM dsh_started d JOIN file_batches b
                    ON json_extract(b.metadata_json,'$.workspace_run_id')=d.run_id
                    JOIN review_tasks t ON b.id=t.batch_id WHERE t.id=?""", (task_id,)).fetchone()
            self.context.review_run = row[1] if row else None
            self.context.agent_task = task_id if row and row[0] == "agent" else ""
            with self.lock:
                self.context.identity = self.run_identity.get(row[1], self.identity) if row else self.identity
                if self.context.agent_task:
                    self.agent_identity[task_id] = self.context.identity
            try:
                original_task(task_id)
            except asyncio.CancelledError:
                if task_id not in self.cancelled:
                    raise
            finally:
                with self.lock:
                    self.cancelled.discard(task_id)
                    self.agent_identity.pop(task_id, None)
                    if row:
                        self.finished_tasks.setdefault(row[1],set()).add(task_id)
                        self.forget_finished(row[1])
                    self.worker_finished.notify_all()
                self.context.review_run = None
                self.context.identity = None
                self.context.agent_task = ""
        review_service._run_review_task = run

        class Registry:
            @staticmethod
            def create_adapter(name, provider):
                task = getattr(pool.context, "agent_task", "")
                if not task:
                    adapter = original_provider(name, provider)
                    if isinstance(adapter, DshBatchAdapter) and getattr(pool.context, "review_run", None):
                        adapter.recover_review_rows = partial(recover_review_rows, detached=True)
                    return adapter
                provider.timeout_seconds = 1800
                return AgentAdapter(pool, task, provider)
        review_service.ProviderRegistry = Registry

    def forget_finished(self, run_id):
        expected = self.expected_tasks.get(run_id)
        if expected is not None and expected <= self.finished_tasks.get(run_id,set()):
            self.run_identity.pop(run_id, None)
            self.expected_tasks.pop(run_id, None)
            self.finished_tasks.pop(run_id, None)

    def ensure_same_identity(self, packet):
        if packet["taskId"] in self.cancelled:
            raise ValueError("该审校批次已中断。")
        original = self.agent_identity.get(packet["taskId"]) or {}
        # A password reset or a new device login rotates the company token.
        # Older tasks and other providers retain their original key comparison.
        if original.get("accountId"):
            same = original["accountId"] == self.identity.get("accountId")
        else:
            same = original.get("key") == self.identity.get("key")
        if not same:
            raise ValueError("该批次使用的账号已变更。请切回启动时的账号后继续。")

    def next(self, task_ids=None, in_flight=()):
        with self.lock:
            for packet in self.pending.values():
                if packet["packetId"] in in_flight:
                    continue
                if task_ids is not None and packet["taskId"] not in task_ids:
                    continue
                if packet["response"] is None and not packet.get("failure"):
                    self.ensure_same_identity(packet)
                    identity = self.agent_identity[packet["taskId"]]
                    return {"state":"packet","route":identity.get("route"),"dedicated":bool(identity.get("dedicated")),
                            **({"batchBounds":packet["batchBounds"]} if packet.get("batchBounds") and identity.get("route") else {}),
                            **{k:packet[k] for k in ("packetId","taskId","messages","kind","batchNo")}}
        return {"state":"waiting"}

    def answer(self, packet_id, content, from_execution_model=False):
        import json
        if not isinstance(content, dict) or not isinstance(content.get("items"), list):
            raise ValueError("必须为当前整批提交含 items 的 JSON 对象")
        if "partialReason" in content and (
            not from_execution_model or content["partialReason"] not in ("truncated","incomplete","timeout","settled","unconfirmed")
        ):
            raise ValueError("无效的部分批次回执")
        encoded = json.dumps(content, ensure_ascii=False)
        with self.lock:
            packet = self.pending.get(packet_id)
            old = packet["response"] if packet else self.done.get(packet_id)
            if old is not None:
                if encoded == old:
                    return {"accepted": True}
                raise ValueError("该批次已经提交")
            if not packet:
                raise ValueError("当前会话没有此待处理批次")
            self.ensure_same_identity(packet)
            if self.agent_identity[packet["taskId"]].get("dedicated") and not from_execution_model:
                raise ValueError("该批次由指定审校模型自动提交。任务转入后台后请等待完成通知。")
            packet["response"] = encoded
        return {"accepted":True}

    def fail_execution(self,packet_id,reason=None):
        reasons = {
            "truncated": "模型回复达到长度上限，未得到完整审校结果。",
            "settled": "此批已经计费，未收到完整结果。",
            "incomplete": "模型回复不完整，恢复后仍有条目无法可靠对应。",
            "invalid_json": "模型回复无法解析为审校结果。",
            "timeout": "等待模型回复超时，回执未确认，未自动重发。",
            "unconfirmed": "模型回执未确认，未自动重发。",
            "unavailable": "暂时无法连接公司模型网关。",
        }
        detail = reasons.get(reason) if isinstance(reason, str) else None
        with self.lock:
            packet=self.pending.get(packet_id)
            if packet and packet["response"] is None:
                packet["failure_type"]=reason if detail else "execution_model"
                packet["failure"]=detail or "指定的审校模型未成功返回本批结果。"


class AgentAdapter:
    def __init__(self, pool, task, provider):
        self.pool, self.task, self.provider = pool, task, provider
        if pool.agent_identity.get(task, {}).get("route"):
            self.recover_review_rows = recover_review_rows

    async def send_prompt(self, request, attempt=1):
        # The same unfinished items keep this id across a process restart, so
        # the managed ledger can recognize the logical batch. A different item
        # set is a different batch.
        meta = request.metadata if isinstance(request.metadata, dict) else {}
        package = meta.get("package")
        if isinstance(package, list) and package and all(isinstance(item, dict) and "id" in item for item in package):
            # Database row ids survive a restart. Compact wire ids restart at 1
            # in every package, so they cannot identify a batch by themselves.
            rows = [str(item["id"]) for item in package]
        else:
            wire = meta.get("wire_ids")
            rows = [str(item) for item in wire] if isinstance(wire, list) and wire else None
        if rows:
            identity = [str(self.task), request.task_type, rows]
        else:
            identity = [str(self.task), request.task_type, meta.get("package_index"), meta.get("batch_json") or request.prompt]
        key = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        started = time.monotonic()
        packet = {"packetId":key, "taskId":self.task, "messages":copy.deepcopy(request.messages),
                  "kind":request.task_type, "batchNo":request.metadata.get("package_index", 1), "response":None}
        # Offsets cross the Python / JavaScript boundary; JS strings use UTF-16 units.
        text = request.messages[-1]["content"]
        encoded = request.metadata.get("batch_json") or request.prompt
        try:
            batch = json.loads(encoded)
        except (ValueError, TypeError):
            batch = None
        if isinstance(batch, dict) and isinstance(batch.get("items"), list) and text.count(encoded) == 1:
            prefix = text[:text.index(encoded)]
            start = len(prefix.encode("utf-16-le")) // 2
            packet["batchBounds"] = [start, start + len(encoded.encode("utf-16-le")) // 2]
        run_id = getattr(self.pool.context, "review_run", None)
        if run_id:
            review_service._add_log(self.task, "info",
                f"模型批次 runId={run_id} batchNo={packet['batchNo']} packetId={key}")
        with self.pool.lock:
            self.pool.pending[key] = packet
        try:
            while True:
                with self.pool.lock:
                    response = packet["response"]
                    if packet.get("failure"):
                        return LLMResponse(request.task_id, request.task_type, "", "DSH", self.provider.model,
                                           int((time.monotonic()-started)*1000),attempt,False,
                                           error=packet["failure"],error_type=packet["failure_type"],retryable=False)
                if response is not None:
                    reason = json.loads(response).get("partialReason")
                    return LLMResponse(request.task_id,request.task_type,response,"DeepSeek",self.provider.model,
                                       int((time.monotonic()-started)*1000),attempt,True,
                                       response_metadata={"partial_reason":reason} if reason else {})
                await asyncio.sleep(.12)
        finally:
            with self.pool.lock:
                self.pool.pending.pop(key,None)
                if packet["response"] is not None:
                    self.pool.done[key] = packet["response"]
                    if len(self.pool.done) > 64:
                        self.pool.done.pop(next(iter(self.pool.done)))

    async def close(self):
        pass

