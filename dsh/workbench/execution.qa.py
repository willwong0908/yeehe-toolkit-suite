"""Disposable DSH desktop and loopback model for exercising real plugin calls."""
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import yaml
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from openpyxl import Workbook

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from translation_preview import ROOT, desktop_program, prepare, write_json

TRANSLATE = """
const ctx=await tools.yeehe_translation_context({fileId:"route.xlsx"});
const row={source:"打开",sheet:"UI",excelRow:2,sourceCol:1,targetCol:2};
const generated=await tools.yeehe_translation_batch({sourceLanguage:"中文",targetLanguage:"英语",rows:[row]});
console.log(await tools.yeehe_translation_export({fileId:"route.xlsx",layouts:[{sheet:"UI",headerRow:1,dataStartRow:2,sourceCol:1,sourceLanguage:"中文",targets:[{column:2,language:"英语"}]}],rows:[{...row,generationId:generated.generationId,generationRow:1}]}));
"""
REVIEW = """
const inspected=await tools.yeehe_review_inspect({files:["review.xlsx"]});
const attached=inspected.files[0].attachmentId;
const plan=await tools.yeehe_review_prepare({attachments:[attached],mappings:[{attachment_id:attached,language:"英语",scope:"UI",header_row:1,data_start_row:2,source_column_index:0,target_column_index:1}],sourceLanguage:"中文"});
const launched=await tools.yeehe_review_start({runId:plan.runId});
console.log(launched);
"""
NEXT = """
const current=await tools.yeehe_review_status({});
const progress=await tools.yeehe_review_next({runId:current.run.id});
console.log(progress);
if(progress.tasks&&progress.tasks.some(t=>t.status==="completed")){
 const id=progress.tasks.find(t=>t.status==="completed").id;
 console.log(await tools.yeehe_review_report({taskId:id}));
 console.log(await tools.yeehe_review_export({taskId:id}));
}
"""
def review_rows(data):
    if data.get("tools") or not data.get("messages"):
        return []
    prompt = str(data["messages"][-1]["content"])
    for offset in re.finditer(r'\{\s*"items"\s*:', prompt):
        try:
            payload, _ = json.JSONDecoder().raw_decode(prompt[offset.start():])
        except ValueError:
            continue
        rows = payload.get("items")
        if rows and isinstance(rows[0], dict) and "source" in rows[0]:
            return rows
    return []


def translation_batch_fixture(data):
    messages=data.get("messages",[])
    if not messages or "QA_FAST_WORKBOOK" not in str(messages[-1].get("content","")): return []
    try:
        payload=json.loads(messages[-1]["content"])
        return payload.get("rows",[]) if "targetLanguage" in payload else []
    except (ValueError,TypeError,AttributeError): return []


def exchange(data):
    model = data["model"]
    messages = data.get("messages",[])
    # Replay the coordinator deterministically; attachment ingestion, tool calls,
    # project scoping, worker, approvals and exports run through the desktop.
    probes = {
        "QA_ATTACHMENT_REVIEW": """
const {files}=await tools.yeehe_review_attached({});
const id=files[0].fileId;
const page=await tools.yeehe_review_readRows({attachmentId:id,limit:2});
const again=await tools.yeehe_review_attached({fileId:id});
if(again.files[0].attachmentId!==page.attachmentId)throw Error("Unstable attachment ID");
const plan=await tools.yeehe_review_prepare({attachments:[id],mappings:[{attachment_id:id,scope:page.sheet||page.sheets[0],source_column_index:1,target_column_index:4,language:"英语",header_row:1,data_start_row:2}],sourceLanguage:"中文",targetLanguages:["英语"]});
const result=await tools.yeehe_review_start({runId:plan.runId,exportFiles:true});
console.log(JSON.stringify({state:result.state,reports:result.reports?.map(r=>({processed:r.processed,output:r.file||r.outputPath}))}));
""",
        "QA_ATTACHMENT_PREPROCESS": """
const {files}=await tools.yeehe_preprocess_inspect_source({});
if(files.length!==1||!files[0].fileId)throw Error("Attachment missing");
const file=files[0].fileId;
const page=await tools.yeehe_preprocess_read_rows({file,limit:2});
const preview=await tools.yeehe_preprocess_preview({file,sheet:page.sheet,column:"B",headerRow:1,dataStartRow:2});
const job=await tools.yeehe_preprocess_classic_start({mode:"nontrans",files:[{path:file,layouts:{[page.sheet]:{columns:["B"],headerRow:1,dataStartRow:2}}}]});
console.log(JSON.stringify({task:preview.taskId,total:preview.total,job:job.job,status:job.status}));
""",
        "QA_ATTACHMENT_TRIGGER": 'await tools.yeehe_preprocess_read_rows({file:"missing-qa-input.xlsx",limit:1});',
    }
    if any(t.get("function",{}).get("name")=="run_code" for t in data.get("tools",[])):
        user = next((str(m["content"]) for m in reversed(messages) if m["role"]=="user" and any(key in str(m["content"]) for key in probes)),"")
        for marker,code in probes.items():
            if marker in user:
                if messages[-1]["role"]=="tool":
                    if marker=="QA_ATTACHMENT_TRIGGER":
                        seen=any("待诊断：" in str(m["content"]) and "yeehe_preprocess_read_rows" in str(m["content"]) for m in messages if m["role"] in ("system","developer"))
                        return "QA incident observed" if seen else "QA incident absent",None
                    output=str(messages[-1]["content"])
                    return (marker+" "+output[-800:]),None
                return None,code
    batch = translation_batch_fixture(data)
    if batch:
        return json.dumps({"items":[{"id":r["id"], "translation":f"QA {model} {r['id']}"} for r in batch]}),None
    if model == "chat" and any(m.get("role")=="user" and "QA_FAST_WORKBOOK" in str(m.get("content")) for m in messages):
        if messages[-1]["role"]=="tool":
            output=str(messages[-1].get("content",""))
            return ("QA workbook complete" if "completed" in output and "written" in output else "QA failed "+output[:420]),None
        return None,'const c=await tools.yeehe_translation_context({});const w=c.sheets?c:await tools.yeehe_translation_context({fileId:c.files[0].fileId});const layouts=w.sheets.map(s=>({sheet:s.name,headerRow:1,dataStartRow:2,sourceCol:1,sourceLanguage:"中文",targets:[{column:2,language:"英语"}]}));console.log(await tools.yeehe_translation_workbook({layouts}));'
    if model=="chat" and any(m.get("role")=="user" and "QA_PLUGIN_REPAIR_CHECK" in str(m.get("content")) for m in messages):
        if messages[-1]["role"]=="tool":
            output=str(messages[-1].get("content",""))
            return ("QA repair checkout OK" if "index.mjs" in output and "baseHash" in output else "QA repair checkout failed "+output[:240]),None
        return None,'console.log(await tools.yeehe_plugin_repair({op:"checkout",plugin:"review"}));'
    if model == "chat" and any(m.get("role") == "user" and "QA_SCOPE_PROBE" in str(m.get("content")) for m in messages):
        # Read only model-facing instructions, excluding the user's probe message.
        prompt = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") in ("system", "developer"))
        for marker in ("QA目标甲", "QA目标乙"):
            if marker in prompt and "英语" in prompt[max(0,prompt.index(marker)-120):prompt.index(marker)+120]:
                return "模型收到英语与" + marker,None
        return "模型未收到本轮完整语种",None
    if model=="preprocessor":
        prompt=messages[-1]["content"]
        if "Items:\n" in prompt and prompt.startswith(("Extract non-translatable","Group these non-translatable")):
            items=json.loads(prompt.rsplit("Items:\n",1)[1])
            pattern=r"\{\{[A-Za-z_][A-Za-z_0-9]*\}\}"
            if prompt.startswith("Extract"):
                return json.dumps({"items":[{"id":r["id"],"elements":[{"element":e,"element_type":"brace"}
                    for e in re.findall(pattern,r["text"])]} for r in items]}),None
            return json.dumps({"rules":[{"covered_ids":[r["id"] for r in items],"name":"template_variables",
                "pattern":pattern,"empty_pattern":pattern,"element_type":"brace","examples":[r["element"] for r in items[:3]]}]}),None
        try: rows=json.loads(prompt)["rows"]
        except (ValueError, TypeError, KeyError):
            ids=list(dict.fromkeys(re.findall(r'"id"\s*:\s*"([^"]+)"',prompt)))
            return json.dumps({"items":[{"id":i,"surface_forms":[]} for i in ids]}),None
        decisions=[{"id":r["id"],"term":"月影港","category":"地点","quote":"月影港"} for r in rows if "月影港" in r["source"]]
        return json.dumps({"checked":[r["id"] for r in rows],"decisions":decisions},ensure_ascii=False),None
    if model=="translator":
        return json.dumps({"items":[{"id":1,"translation":"Open from translator","used":[]}]}),None
    if model=="reviewer" or model=="chat" and review_rows(data):
        ids = [row["id"] for row in review_rows(data)]
        if "Open window " in str(messages[-1]["content"]):
            return json.dumps({"items":[{"id":i,"has_issue":False,"issue":"","issue_type":"","suggestion":""} for i in ids]}),None
        return json.dumps({"items":[{"id":i,"has_issue":True,"issue":"Open 和 Close 方向相反","issue_type":"错译","suggestion":"Open"} for i in ids]},ensure_ascii=False),None
    if "run_code" not in [t["function"]["name"] for t in data.get("tools",[])]:
        return "QA",None
    turn=next((i for i in reversed(range(len(messages))) if messages[i]["role"]=="user"
               and re.search("QA_(TRANSLATE|REVIEW|FOLLOW|BYPASS|TRIAL|EXPORT_LAST|PRESENT)",str(messages[i].get("content","")))),None)
    if turn is None:return "QA",None
    transcript=str(messages[turn].get("content",""))
    if "QA_REVIEW_BACKGROUND" in transcript:
        notice = next((str(m.get("content","")) for m in messages[turn+1:]
                       if m["role"] in ("user","developer","system") and "outputFile" in str(m.get("content",""))),None)
        if notice: return "QA background complete",None
    previous=next((m for m in reversed(messages[turn+1:]) if m["role"]=="tool"),None)
    if previous:
        output=str(previous.get("content",""))
        if "CODE_RUN_FAILED" in output or "ToolCallError" in output:
            if "QA_BYPASS" in transcript and "指定翻译模型" in output: return "QA rejected unapproved translation",None
            return "QA error "+output[:300],None
        if "QA_REVIEW_BACKGROUND" in transcript:
            return ("QA background started" if "background" in output and "jobId" in output else "QA error "+output[:300]),None
        if "QA_REVIEW" in transcript and "outputFile" not in output and sum(m["role"]=="tool" for m in messages)<30:
            time.sleep(.3)
            return None,NEXT
        return "QA complete",None
    if "QA_PRESENT" in transcript:
        return None,'console.log(await tools.present({files:[{path:"route.xlsx",description:"工作簿预览验收"}]}));'
    if "QA_TRANSLATE" in transcript: return None,TRANSLATE
    if "QA_REVIEW_FOLLOW" in transcript or "QA_REVIEW_BACKGROUND" in transcript:
        return None,REVIEW.replace('review.xlsx','review-large.xlsx').replace('start({runId:plan.runId})','start({runId:plan.runId,exportFiles:true})')
    if "QA_REVIEW" in transcript: return None,REVIEW
    if "QA_TRIAL" in transcript:return None,TRANSLATE.split("console.log(await tools.yeehe_translation_export")[0]+"console.log(generated);"
    if "QA_EXPORT_LAST" in transcript:
        previous_text=" ".join(str(m.get("content","")) for m in messages[:turn] if m["role"]=="tool")
        ids=re.findall(r"generationId: '([0-9a-f-]{36})'",previous_text)
        if not ids:return "QA error no specialist batch",None
        return None,TRANSLATE.split("const generated=")[0]+f'const generated={{generationId:"{ids[-1]}"}};\nconsole.log(await tools.yeehe_translation_export'+TRANSLATE.split("console.log(await tools.yeehe_translation_export")[1]
    if "QA_FOLLOW" in transcript or "QA_BYPASS" in transcript:
        return None,'console.log(await tools.yeehe_translation_export({fileId:"route.xlsx",layouts:[{sheet:"UI",headerRow:1,dataStartRow:2,sourceCol:1,sourceLanguage:"中文",targets:[{column:2,language:"英语"}]}],rows:[{sheet:"UI",excelRow:2,sourceCol:1,targetCol:2,source:"打开",translation:"Open from chat",used:[]}]}));'
    return "QA",None


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass

    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages=data.get("messages",[])
        last=next((m for m in reversed(messages) if m["role"]=="tool"),{})
        with (self.server.directory/"requests.jsonl").open("a",encoding="utf8") as events:
            events.write(json.dumps({"model":data["model"],"path":self.path,"reasoning_effort":data.get("reasoning_effort"),"runCode":any(t.get("function",{}).get("name")=="run_code" for t in data.get("tools",[])),"reviewIds":[row["id"] for row in review_rows(data)],"reviewSources":[row["source"] for row in review_rows(data)],"translationRows":len(translation_batch_fixture(data)),"toolResult":str(last.get("content",""))[:1600]},ensure_ascii=False)+"\n")
        if data["model"]=="preprocessor" and self.headers.get("Authorization")!="Bearer local-preprocessor-only":
            self.send_error(403); return
        if data["model"]=="reviewer" and (self.server.directory/"delay-review").is_file():
            marker=self.server.directory/"review-entered"
            if not marker.exists():
                marker.touch()
                time.sleep(17)  # Cross the real 15s foreground budget once per test.
        if data["model"]=="preprocessor" and (self.server.directory/"delay-classic").exists() and '"scope"' not in str(messages[-1]["content"]):
            (self.server.directory/"classic-entered").touch()
            time.sleep(5)
        content,code=exchange(data)
        delta={"role":"assistant"}
        if code:
            delta["tool_calls"]=[{"index":0,"id":"call_"+uuid4().hex[:16],"type":"function","function":{
                "name":"run_code","arguments":json.dumps({"code":code,"description":"验证译禾模型路由"},ensure_ascii=False)}}]
        else:
            delta["content"]=content
        head={"id":"local-"+uuid4().hex,"created":int(time.time()),"model":data["model"]}
        reason="tool_calls" if code else "stop"
        if data.get("stream"):
            chunks=[dict(head,object="chat.completion.chunk",choices=[dict(index=0,delta=d,finish_reason=f)]) for d,f in ((delta,None),({},reason))]
            body=("".join("data: "+json.dumps(c)+"\n\n" for c in chunks)+"data: [DONE]\n\n").encode()
            mimetype="text/event-stream"
        else:
            body=json.dumps(dict(head,object="chat.completion",choices=[dict(index=0,message=delta,finish_reason=reason)])).encode()
            mimetype="application/json"
        self.send_response(200); self.send_header("Content-Type",mimetype); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)


def main():
    if len(sys.argv)>1:
        base=Path(sys.argv[1]).resolve()
        if base.parent!=Path(tempfile.gettempdir()).resolve() or not (base/".qa-dual-model").is_file():
            raise ValueError("仅支持恢复此脚本创建的临时验收目录")
    else:
        base=Path(tempfile.mkdtemp(prefix="yeehe-dual-model-"))
        (base/".qa-dual-model").touch()
    exe,_=desktop_program(base)
    prepare(base,exe)
    docs=base/"workspaces"
    workspace=docs/"deepseek-harness"/"default-workspace"
    workspace.mkdir(parents=True,exist_ok=True)
    project_folders = {name: base/"qa-projects"/name for name in ("AI 翻译", "AI 审校", "文件预处理")}
    for folder in project_folders.values():
        folder.mkdir(parents=True, exist_ok=True)
    for module,name,target in [("AI 翻译","route",""),("AI 审校","review","Close")]:
        book=Workbook();sheet=book.active;sheet.title="UI"
        sheet.append(["简体中文","英语"]);sheet.append(["打开",target]);book.save(project_folders[module]/(name+".xlsx"));book.close()
    book=Workbook();sheet=book.active;sheet.title="UI"
    sheet.append(["简体中文","英语"])
    for i in range(79):
        sheet.append([f"打开界面{i}",f"Open window {i}"])
    book.save(project_folders["AI 审校"]/"review-large.xlsx");book.close()
    book=Workbook();sheet=book.active;sheet.title="术语"
    sheet.append(["原文"]);sheet.append(["拾取星尘罗盘。"]);sheet.append(["前往月影港。"]);book.save(project_folders["文件预处理"]/"terms.xlsx");book.close()
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    server.directory=base
    threading.Thread(target=server.serve_forever,daemon=True).start()
    conf=base/"home/profiles/desktop/cordis.patch.yml"
    settings=yaml.safe_load(conf.read_text(encoding="utf8"))
    for entry in settings:
        if entry["id"]=="workspace-controller": entry["config"]["documentsDirectory"]=str(docs)
        if entry["id"]=="agent-default-model": entry["config"]={"provider":"dual-qa","model":"chat"}
    models=[dict(id=x,name="QA "+x,contextWindow=131072,maxTokens=4096,
                 reasoningEfforts=False if x=="plain" else {"low":"low","high":"high"})
            for x in ["chat","translator","reviewer","plain"]]
    settings=[entry for entry in settings if entry["id"]!="llm-pi-ai"]
    settings.append({"id":"llm-pi-ai","config":{"providers":{"dual-qa":{"displayName":"QA models","api":"openai-completions","apiKeyEnv":"YEEHE_PREVIEW_MARKER","baseURL":f"http://127.0.0.1:{server.server_port}/v1","compat":{"supportsReasoningEffort":True},"models":models},
        "preprocess-qa":{"displayName":"QA preprocess","api":"openai-completions","apiKeyEnv":"YEEHE_PREPROCESS_MARKER","baseURL":f"http://127.0.0.1:{server.server_port}/preprocess-only/v1","models":[dict(id="preprocessor",name="QA extraction",contextWindow=65536,maxTokens=4096)]}}}})
    write_json(conf,settings)
    store=base/"home/yeehe-workbench";store.mkdir(exist_ok=True)
    with sqlite3.connect(store/"projects.sqlite") as db:
        db.execute("CREATE TABLE IF NOT EXISTS module_models(module TEXT PRIMARY KEY, selection TEXT NOT NULL)")
        db.executemany("INSERT OR IGNORE INTO module_models VALUES(?,?)",[(m,json.dumps({"provider":"dual-qa","model":"chat"})) for m in ["review","translate"]])
        db.execute("INSERT OR IGNORE INTO module_models VALUES(?,?)",("preprocess",json.dumps({"provider":"preprocess-qa","model":"preprocessor"})))
    env={k:v for k,v in os.environ.items() if k.upper() in "SYSTEMROOT WINDIR COMSPEC PROCESSOR_ARCHITECTURE OS NUMBER_OF_PROCESSORS PATHEXT PROGRAMFILES PROGRAMFILES(X86) PROGRAMDATA PUBLIC TEMP TMP USERPROFILE USERNAME HOMEPATH HOMEDRIVE LOCALAPPDATA APPDATA PATH LANG".split()}
    env.update(DSH_HOME=str(base/"home"),YEEHE_ASSISTANT_DATA=str(base),YEEHE_DSH_REPO=str(ROOT.parent),YEEHE_PYTHON=sys.executable,YEEHE_DSH_RELEASE="0",PYTHONUTF8="1",YEEHE_PREVIEW_MARKER="local-model-test",YEEHE_PREPROCESS_MARKER="local-preprocessor-only")
    print(base,flush=True)
    with (base/"desktop.log").open("wb") as log:
        subprocess.run([str(exe),"--user-data-dir="+str(base/"desktop-data"),"--remote-debugging-address=127.0.0.1","--remote-debugging-port=0","--lang=zh-CN"],env=env,cwd=workspace,stdout=log,stderr=log)


if __name__=="__main__": main()
