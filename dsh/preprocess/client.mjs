// Browser face registered with DSH's desktop module loader.
window.__ModuleLoader__.load({
  id: "@yeehe/dsh-preprocess",
  factory(require) {
    const React = require("react");
    const { createElement: h, useEffect, useRef, useState } = React;
    const panelId = "yeehe-preprocess";
    const css = `
      .yh-preprocess { height:100%; overflow:auto; box-sizing:border-box; color:var(--dsw-alias-label-primary,inherit); font:inherit; }
      .yh-preprocess main { max-width:760px; margin:0 auto; padding:clamp(20px,5vw,56px) clamp(16px,4vw,40px) 60px; }
      .yh-preprocess h1 { font-size:24px; font-weight:650; margin:0 0 24px; }
      .yh-preprocess h2 { font-size:16px; font-weight:650; margin:0 0 12px; }
      .yh-preprocess section { border-top:1px solid var(--yh-line); margin-top:20px; padding-top:20px; }
      .yh-preprocess { --yh-line:color-mix(in srgb,currentColor 21%,transparent); --yh-muted:var(--dsw-alias-label-secondary,currentColor); }
      .yh-preprocess p { margin:8px 0 12px; overflow-wrap:anywhere; }
      .yh-preprocess label { display:grid; gap:6px; min-width:0; }
      .yh-preprocess label>span { font-size:13px; font-weight:600; }
      .yh-preprocess input,.yh-preprocess select,.yh-preprocess textarea,.yh-preprocess button {
        font:inherit; color:inherit; background:var(--dsw-alias-bg-base,Canvas); border:1px solid var(--yh-line);
        border-radius:7px; padding:7px 10px; min-width:0; box-sizing:border-box;
      }
      .yh-preprocess input,.yh-preprocess select,.yh-preprocess textarea { width:100%; }
      .yh-preprocess textarea { resize:vertical; min-height:52px; }
      .yh-preprocess button { cursor:pointer; }
      .yh-preprocess button:hover:enabled { border-color:currentColor; }
      .yh-preprocess .yh-primary { color:var(--dsw-alias-bg-base,Canvas); background:var(--dsw-alias-label-primary,CanvasText); font-weight:600; }
      .yh-preprocess button:disabled { opacity:.46; cursor:default; }
      .yh-preprocess :is(button,input,select,textarea):focus-visible { outline:2px solid var(--dsw-alias-label-primary,Highlight); outline-offset:2px; }
      .yh-preprocess .yh-actions { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-top:12px; }
      .yh-preprocess .yh-pair { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(185px,100%),1fr)); gap:12px; }
      .yh-preprocess .yh-meta { font-size:13px; color:var(--yh-muted); }
      .yh-preprocess .yh-table { border-collapse:collapse; width:100%; font-size:14px; margin:8px 0 16px; display:block; overflow-x:auto; -webkit-overflow-scrolling:touch; }
      .yh-preprocess .yh-table thead,.yh-preprocess .yh-table tbody { display:table; width:100%; min-width:max-content; }
      .yh-preprocess .yh-table caption { text-align:left; font-weight:600; margin-bottom:4px; }
      .yh-preprocess .yh-table td,.yh-preprocess .yh-table th { text-align:left; vertical-align:top; padding:7px 0; border-bottom:1px solid var(--yh-line); }
      .yh-preprocess .yh-table th { width:56px; font-size:12px; font-weight:500; color:var(--yh-muted); }
      .yh-preprocess .yh-text { white-space:pre-wrap; overflow-wrap:anywhere; margin:4px 0 8px; }
      .yh-preprocess .yh-row { margin:0 0 14px; }
      .yh-preprocess .yh-message { padding:8px 12px; border-inline-start:3px solid currentColor; }
    `;

    function button(label, onClick, disabled = false, primary = false) {
      return h("button", { type:"button", onClick, disabled, className:primary ? "yh-primary" : undefined }, label);
    }
    function field(label, control) {
      return h("label", null, h("span", null, label), control);
    }
    function actions(...items) {
      return h("div", {className:"yh-actions"}, ...items);
    }
    function option(value, label = value) {
      return h("option", {key:value, value}, label);
    }
    function meta(text) {
      return h("p", {className:"yh-meta"}, text);
    }
    function unwrap(result) {
      if (result.ok) return result.value;
      throw new Error(result.error?.message || "请求失败，请重试");
    }
    function reviewSummary(result) {
      const r = result?.review;
      if (!r) return null;
      const label = r.mode === "full" ? "全量复核" : "重点复核";
      return meta(label+" · 已核 "+r.checked+" / "+r.total+" 条 · 补入 "+r.added+" · 移除 "+r.removed+
        " · 改分类 "+r.reclassified+" · "+(r.usageIncomplete?"已记录 ":"")+r.totalTokens+" token");
    }
    function WorkbookForm({api, sessionId}) {
      const [task, setTask] = useState(null);
      const [file, setFile] = useState("");
      const [scope, setScope] = useState("");
      const [files, setFiles] = useState(null);
      const [page, setPage] = useState(null);
      const [termsByRow, setTermsByRow] = useState({});
      const [selection, setSelection] = useState(null);
      const [fields, setFields] = useState([]);
      const [busy, setBusy] = useState("正在读取任务");
      const [error, setError] = useState("");
      const mounted = useRef(false);
      const pending = useRef(false);
      const call = (op, args = {}) => api.call(sessionId, op, args);
      function showTask(data) {
        if (data.status === "empty") return;
        setTask(current => current?.taskId === data.taskId ? {...current, ...data} : data);
        setFile(data.sourceRef || data.file);
        setScope(data.scope || "");
      }
      useEffect(() => {
        mounted.current = true;
        let active = true;
        call("status").then(data => { if (active) showTask(data); })
          .catch(e => { if (active) setError(e.message); })
          .finally(() => { if (active) setBusy(""); });
        return () => { active = false; mounted.current = false; };
      }, [sessionId]);
      async function run(label, fn) {
        if (pending.current) return;
        pending.current = true;
        setBusy(label);
        setError("");
        try { await fn(); }
        catch (e) { if (mounted.current) setError(e.message || "操作失败，请重试"); }
        finally { pending.current = false; if (mounted.current) setBusy(""); }
      }
      function chooseFile(value) {
        setFile(value);
        setSelection(null); setFields([]);
        setTask(null);
        setPage(null);
        setTermsByRow({});
        setError("");
      }
      function preview(sheet, column, fullSample = false) {
        return run("正在读取源文件", async () => {
          const args = {file:file.trim()};
          if (fields.length) args.fields = fields;
          if (sheet) args.sheet = sheet;
          if (column) args.column = column;
          if (fullSample) args.fullSample = true;
          const next = await call("preview", args);
          if (next.state === "needs_selection") {setSelection(next); return}
          showTask(next);
          if (fullSample) setScope(scope);
        });
      }
      function listFiles() {
        return run("正在查找工作簿", async () => {
          const found = await call("inspect_source", {includeHeaders:false});
          if (!mounted.current) return;
          setFiles(found.files);
        });
      }
      function reviewAndExport() {
        return run("正在复核已提取术语", async () => {
          let current = await call("finish", {taskId:task.taskId});
          if (!mounted.current) return;
          showTask(current);
          while (mounted.current && current.status === "reviewing") {
            current = await call("review_step", {taskId:task.taskId, cursor:current.review.checked});
            if (mounted.current) showTask(current);
          }
        });
      }
      function refresh() {
        return run("正在读取进度", async () => {
          const current = await call("status", {taskId:task.taskId});
          if (current.offset !== task.offset || current.status !== task.status) {
            setPage(null); setTermsByRow({});
          }
          showTask(current);
        });
      }
      function loadBatch() {
        return run("正在读取原文", async () => {
          const next = await call("batch", {taskId:task.taskId, offset:task.offset, limit:8});
          setPage(next); setTermsByRow({});
        });
      }
      function saveBatch() {
        return run("正在保存本批", async () => {
          const terms = [];
          for (const {row, text} of page.rows) {
            const entries = new Set((termsByRow[row] || "").split(/\r?\n/).map(s => s.trim()).filter(Boolean));
            for (const term of entries) {
              if (!text.includes(term)) throw new Error("请逐字引用第 " + row + " 行的原文。“" + term + "”未在该行出现。");
              terms.push({row, term});
            }
          }
          showTask(await call("commit", {taskId:task.taskId, offset:page.offset, terms}));
          setPage(null); setTermsByRow({});
        });
      }
      const disabled = Boolean(busy);
      const isPreview = task?.status === "preview";
      const confirmed = task?.status === "confirmed";
      const finished = task?.status === "finished";
      const reviewing = task?.status === "reviewing";
      const remaining = (task?.total || 0) - (task?.offset || 0);
      const hasDraft = Object.values(termsByRow).some(v => v.trim());
      return h(React.Fragment, null,
        !confirmed && !finished && !reviewing && h("section", null,
          h("h2", null, "源文件"),
          field("工作区相对路径", h("input", {value:file, disabled, placeholder:"例如 本地化/游戏文本.xlsx", onChange:e => chooseFile(e.target.value)})),
          actions(button("选择工作区文件", listFiles, disabled), button("读取文件", () => preview(), disabled || !file.trim() || Boolean(selection && !fields.length), true)),
          selection && h("fieldset",null,h("legend",null,"提取正文的字段"),
            ...selection.fields.map(({path})=>h("label",{key:path},h("input",{type:"checkbox",checked:fields.includes(path),disabled,onChange:e=>{
              const checked=e.target.checked;setFields(old=>checked?[...old,path]:old.filter(item=>item!==path));setTask(null)
            }}),path)),
            selection.nextOffset!=null && button("更多字段",()=>run("正在读取字段",async()=>{
              const next=await call("read_rows",{file:file.trim(),fieldOffset:selection.nextOffset})
              setSelection({...next,fields:[...selection.fields,...next.fields]})
            }),disabled)),
          files !== null && files.length > 0 && field("找到的文件", h("select", {value:files.some(f => f.path === file) ? file : "", disabled,
            onChange:e => chooseFile(e.target.value)}, option("", "请选择文件"), ...files.map(f => option(f.path, f.fileId ? f.name : f.path))))),
        isPreview && h("section", null,
          h("h2", null, "预览原文"),
          !task.document && h("div", {className:"yh-pair"},
            field("工作表", h("select", {value:task.sheet, disabled, onChange:e => preview(e.target.value)}, ...(task.sheets || [task.sheet]).map(s => option(s)))),
            field("原文列", h("select", {value:task.column, disabled, onChange:e => preview(task.sheet, e.target.value)},
              !task.column && option("", "选择原文列"), ...(task.columns || [{column:task.column}]).map(c => option(c.column, c.column + (c.header ? " · " + c.header : "")))))),
          !task.column && meta(Object.entries(task.columnExamples || {}).filter(([, v]) => v.length).map(([col, v]) => col + " 列 · " + v.join(" / ")).join("　")),
          task.total ? h("table", {className:"yh-table"},
            h("caption", null, task.previewLimited ? "原文样例 · 预览前 " + task.previewRows + " 行" : "原文样例 · 共 " + task.total + " 行正文"),
            h("tbody", null, ...(task.samples || []).map(s => h("tr", {key:s.row}, h("th", {scope:"row"}, "第 " + s.row + " 行"),
              h("td", {className:"yh-text"}, s.text + (s.truncated ? "…" : ""), s.context && meta(s.context)))))) : meta(!task.column ? "请选择要提取术语的原文列。" : task.previewLimited ? "预览范围内没有正文，确认后会读取整列。" : "这一列没有正文，请选择其他列。"),
          task.previewLimited && task.column && button("从整表补充样例", () => preview(task.sheet, task.column, true), disabled),
          field("提取范围", h("textarea", {value:scope, disabled, placeholder:"例如 只提取角色名、技能名和道具名，跳过通用动词。", onChange:e => setScope(e.target.value)})),
          meta("提取完成后会自动复核术语价值和分类，再导出结果。"),
          actions(button("确认提取范围", () => run("正在确认范围", async () => showTask(await call("confirm", {taskId:task.taskId, scope:scope.trim()}))),
            disabled || !task.column || (!task.total && !task.previewLimited) || !scope.trim(), true))),
        (confirmed || reviewing || finished) && h("section", null,
          h("h2", null, finished ? "提取结果" : "术语提取"),
          h("p", null, task.file + " · " + task.sheet + " · " + task.column + " 列"),
          meta("提取范围 · " + task.scope),
          meta("已判断 " + task.offset + " / " + task.total + " 条" + (task.sourceCount > task.total ? " · 共覆盖 " + task.sourceCount + " 行原文" : "")),
          reviewSummary(task),
          reviewing && actions(button("继续复核并导出", reviewAndExport, disabled, true)),
          finished && h("p", {className:"yh-text"}, "已导出 " + task.termCount + " 个术语。工作区文件：" + task.outputFile),
          confirmed && !page && (remaining > 0 ? actions(
            button("交给 Agent 提取", () => run("正在提交到对话", () => api.handoff(sessionId, task.taskId, () => mounted.current)), disabled, true),
            button("手动选词", loadBatch, disabled), button("刷新进度", refresh, disabled)) :
            actions(button("复核并导出", reviewAndExport, disabled, true))),
          (finished || confirmed && !page) && actions(
            button("打开项目对话", () => api.open(sessionId), disabled),
            button("新建提取任务", () => { chooseFile(""); setScope(""); }, disabled))),
        page && h("section", null,
          h("h2", null, "手动选词 · 第 " + (page.offset + 1) + " 至 " + page.nextOffset + " 条"),
          meta("每行填写一个原文术语。没有符合范围的术语时可以留空。"),
          ...page.rows.map(({row, text, context, occurrences}) => h("div", {key:row, className:"yh-row"},
            h("p", {className:"yh-text"}, text),
            context && meta(context), occurrences > 1 && meta("相同内容及语境共 " + occurrences + " 行"),
            field("第 " + row + " 行的术语", h("textarea", {disabled, rows:2, value:termsByRow[row] || "",
              onChange:e => { const value=e.target.value; setTermsByRow(old => ({...old,[row]:value})); }})))),
          actions(button(hasDraft ? "保存本批术语" : "本批无术语，继续", saveBatch, disabled, true),
            button("返回提取方式", () => { setPage(null); setTermsByRow({}); }, disabled || hasDraft))),
        busy && h("p", {role:"status", className:"yh-meta"}, busy + "…"),
        error && h("p", {role:"alert", className:"yh-message"}, error));
    }
    function ClassicForm({api,sessionId,findFiles}) {
      const [path,setPath]=useState(""),[paths,setPaths]=useState(null),[files,setFiles]=useState([]),[headers,setHeaders]=useState({});
      const [suffix,setSuffix]=useState(".xlsx");
      const [mode,setMode]=useState("both"),[language,setLanguage]=useState("自动检测"),[scope,setScope]=useState("");
      const [status,setStatus]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
      const [rules,setRules]=useState(null);
      const alive=useRef(true);
      const call=(op,args={})=>api.call(sessionId,op,args);
      const running=status?.status==="running";
      const advance=async(fn)=>{
        if(busy)return;setBusy(true);setError("");
        try{await fn()}catch(e){if(alive.current)setError(e.message)}finally{if(alive.current)setBusy(false)}
      };
      useEffect(()=>{let active=true,timer;alive.current=true;
        async function pulse(){try{
          const data=await call("classic_status");if(active)setStatus(data);
        }catch(e){if(active)setError(e.message)}if(active&&running)timer=setTimeout(pulse,2000)}
        pulse();return()=>{active=false;alive.current=false;clearTimeout(timer)};
      },[sessionId,running]);
      function choosePath(p){setPath(p);setFiles([]);setHeaders({});setError("")}
      async function inspect(){
        const data=await call("inspect_source",{path:path.trim()});
        const choices={};
        for(const f of data.files)choices[f.path]=f.headers.filter(s=>/^(?:原文|源文|源文本|文本|source(?: text)?)$/i.test(s.trim()));
        setFiles(data.files);setHeaders(choices);
      }
      const requests=files.filter(f=>f.type==="document" && f.state!=="needs_selection" || headers[f.path]?.length)
        .map(f=>f.state==="needs_selection"?{path:f.path,fields:headers[f.path]}:{path:f.path,headers:headers[f.path]||[]});
      const disabled=busy||running;
      const labels={empty:"",running:"正在提取",failed:"提取失败",finished:"提取完成",stopped:"已停止"};
      return h("div",null,h("section",null,h("h2",null,"批量提取"),
        field("源文件或目录",h("input",{value:path,disabled,placeholder:"工作区相对路径",onChange:e=>choosePath(e.target.value)})),
        actions(field("文件类型",h("select",{value:suffix,disabled,onChange:e=>{setSuffix(e.target.value);setPaths(null)}},
          ...[".xlsx",".xlsm",".xls",".ods",".csv",".tsv",".psv",".docx",".doc",".odt",".pptx",".ppt",".odp",".pdf",".txt",".md",".markdown",".srt",".vtt",".json",".jsonl",".ndjson",".html",".htm",".xml",".resx",".xlf",".xliff",".mqxliff",".sdlxliff",".po",".pot"].map(s=>option(s)))),button("查找项目文件",()=>advance(async()=>{
          const data=await findFiles(suffix);setPaths(data.matches.filter(f=>f.type==="file"&&f.path.toLowerCase().endsWith(suffix)&&!/(?:^|\/)~\$/.test(f.path)).map(f=>f.path));
        }),disabled),button("使用整个工作区",()=>choosePath("."),disabled),button("读取表头",()=>advance(inspect),disabled||!path.trim(),true)),
        paths&&field("工作区文件",h("select",{disabled,value:paths.includes(path)?path:"",onChange:e=>choosePath(e.target.value)},
          option("","请选择文件"),...paths.map(p=>option(p)))),
        files.length>0&&h("div",{className:"yw-block"},h("h3",null,"按文件选择表头"),
          ...files.map(f=>h("fieldset",{key:f.path,style:{border:"1px solid var(--yw-edge)",borderRadius:8,padding:"7px 10px"}},
            h("legend",null,f.fileId ? f.name : f.path),f.type==="document"&&meta(f.state==="needs_selection"?"选择要提取的正文字段。":"读取文档原文。"),
            f.nextOffset!=null && button("更多字段",()=>advance(async()=>{
              const next=await call("read_rows",{file:f.path,fieldOffset:f.nextOffset});
              setFiles(old=>old.map(item=>item.path===f.path?{...item,fields:[...item.fields,...next.fields],nextOffset:next.nextOffset}:item));
            }),disabled),
            h("div",{className:"yw-inline"},...(f.fields?.map(item=>item.path)||f.headers).map(header=>h("label",{key:header,style:{display:"inline-flex",gap:4,alignItems:"center"}},
              h("input",{type:"checkbox",checked:(headers[f.path]||[]).includes(header),disabled,style:{width:"auto"},onChange:e=>{
                const checked=e.target.checked;setHeaders(old=>({...old,[f.path]:checked?[...(old[f.path]||[]),header]:(old[f.path]||[]).filter(x=>x!==header)}));
              }}),header))))),
          h("div",{className:"yh-pair"},field("提取内容",h("select",{disabled,value:mode,onChange:e=>setMode(e.target.value)},
            option("term","术语"),option("nontrans","非译元素"),option("both","术语与非译元素"))),
            field("原文语种",h("input",{disabled,value:language,onChange:e=>setLanguage(e.target.value)}))),
          mode!=="nontrans"&&meta("术语提取完成后会自动复核术语价值和分类，再导出结果。"),
          mode!=="nontrans"&&field("术语收录范围（选填）",h("textarea",{disabled,value:scope,onChange:e=>setScope(e.target.value)})),
          actions(button("开始批量提取",()=>advance(async()=>{
            setStatus(await call("classic_start",{path:path.trim(),headers:[...new Set(requests.flatMap(f=>f.headers))],
              language:language.trim(),scope:scope.trim(),mode,files:requests}));
          }),disabled||!requests.length,true)))),
        status&&status.status!=="empty"&&h("section",null,h("h2",null,labels[status.status]||status.status),
          status.total>0&&h("progress",{value:Number(status.progress)||0,max:Number(status.total),style:{width:"100%"}}),
          status.total>0&&meta(String(status.progress||0)+" / "+status.total),reviewSummary(status),status.message&&h("p",{role:"status"},status.message),
          status.outputFile&&actions(h("span",{className:"yh-text"},"结果文件 · "+status.outputFile),button("打开结果文件",()=>advance(()=>call("classic_open")),busy)),
          running&&button("停止任务",()=>advance(async()=>setStatus(await call("classic_stop"))),busy),
          ["failed","stopped"].includes(status.status)&&button("继续任务",()=>advance(async()=>setStatus(await call("classic_resume"))),busy)),
        h("section",null,button(rules?"收起 Tag 规则":"查看项目 Tag 规则",()=>{if(rules)setRules(null);else advance(async()=>setRules((await call("tag_library")).rules))},busy),
          rules&&(rules.length?h("ul",null,...rules.map(r=>h("li",{key:r.rule_id},h("strong",null,r.name||r.rule_id),r.element_type?" · "+r.element_type:"",
            ...[["匹配",r.pattern],["开始",r.open_pattern],["结束",r.close_pattern],["自闭合",r.empty_pattern]].filter(pair=>pair[1]).map(([label,value])=>h("div",{key:label},label+" ",h("code",null,value))),
            Array.isArray(r.examples)&&r.examples.length?"示例 · "+r.examples.join("、"):""))):meta("此项目尚无 Tag 规则。"))),
        error&&h("p",{role:"alert",className:"yh-message"},error));
    }
    function Panel({api}) {
      useEffect(()=>{api.openProjects()},[api]);
      return null;
    }
    function apply(ctx) {
      const batchUpdates = new EventTarget();
      const api = {
        openProjects:()=>ctx.layout.selectPanel("yeehe-preprocess-workbench"),
        async call(sessionId, op, args) {
          const value=unwrap(await ctx.connection.rpc.call("/api", "yeehe/preprocess", {sessionId, op, ...args}));
          if (op.startsWith("classic_") && value.job && !args?.job)
            batchUpdates.dispatchEvent(new CustomEvent("status",{detail:{sessionId,value}}));
          return value;
        },
        open: sessionId => ctx.uiWorkspace.openSession(sessionId),
        async handoff(sessionId, taskId, isCurrent) {
          await ctx.sessions.using(sessionId, {source:"controllerOperation"}, async ref => {
            const binding = await ref.ready;
            const text = "请使用 yeehe-preprocess 技能，继续本会话已确认提取范围的任务 " + taskId +
              "。直接调用 batch 从已确认的任务读取下一页，然后用 advance 提交本页术语并领取下一页。进入 reviewing 后调用 review_step，以最新 review.checked 作为 cursor 逐批复核，finished 后报告范围、修正数量及文件位置。";
            unwrap(await binding.session.prompt([{type:"text", text}], "queue"));
          });
          if (isCurrent()) ctx.uiWorkspace.openSession(sessionId);
        },
      };
      ctx.slots.inject("yeehe.workbench.tool", () => ctx.slots.register({
        name:"yeehe.workbench.tool", id:"preprocess",
      }, function PreprocessTask({mode,sessionId,openReport,findFiles}) {
        const [historyError,setHistoryError]=useState("");
        useEffect(()=>{let active=true;
          api.call(sessionId,"history",{}).catch(e=>{if(active)setHistoryError(e.message)});
          return ()=>{active=false};
        },[sessionId]);
        if (mode !== "traditional") return historyError?h("p",{role:"alert"},historyError):null;
        const integratedApi = {...api, async call(id,op,args) {
          const value = await api.call(id,op,args);
          if ((op === "finish" || op === "review_step") && value.status === "finished") await openReport({id:value.taskId,title:"术语提取 · "+value.file});

          return value;
        }};
        return h("div",{className:"yh-preprocess",style:{height:"auto",overflow:"visible"}},
          h("style",null,css),historyError&&h("p",{role:"alert"},historyError),h(ClassicForm,{key:sessionId,api,sessionId,findFiles}),
          h("details",{style:{marginTop:20}},h("summary",null,"抽样确认与手动选词"),h(WorkbookForm,{key:sessionId,api:integratedApi,sessionId})));
      }));
      ctx.slots.inject("yeehe.workbench.report", () => ctx.slots.register({
        name:"yeehe.workbench.report",id:"preprocess",
      }, function PreprocessReport({sessionId,reportId}) {
        const [result,setResult]=useState(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
        const classic=reportId.startsWith("classic-");
        const args=classic?{job:reportId.slice(8)}:{taskId:reportId};
        useEffect(()=>{let active=true,updated=false;setError("");setResult(null);
          function update({detail}){
            if(detail.sessionId===sessionId && detail.value.job===args.job){
              updated=true;setError("");setResult(detail.value);
            }
          }
          if(classic)batchUpdates.addEventListener("status",update);
          api.call(sessionId,classic?"classic_status":"status",args).then(v=>{if(active&&!updated)setResult(v)})
            .catch(e=>{if(active)setError(e.message)});
          return ()=>{active=false;batchUpdates.removeEventListener("status",update)};
        },[sessionId,reportId]);
        if(!result)return error?h("p",{role:"alert"},error):meta("正在读取提取结果…");
        async function open(){
          setBusy(true);setError("");
          try{await api.call(sessionId,classic?"classic_open":"open_result",args)}catch(e){setError(e.message)}finally{setBusy(false)}
        }
        return h("div",{className:"yw-block"},h("h3",null,result.file||"批量提取"),
          classic?meta(result.message):meta(result.sheet+" · "+result.column+" 列"),
          result.scope&&h("p",null,"提取范围 · "+result.scope),reviewSummary(result),
          Number(result.total)>0&&h("p",null,"已处理 "+(classic?result.progress:result.offset)+" / "+result.total),
          !classic&&result.sourceCount>result.total&&meta("覆盖原文 "+result.sourceCount+" 行"),
          !classic&&result.status==="finished"&&h("p",null,"已导出 "+result.termCount+" 个术语"),
          result.outputFile&&h("div",null,h("p",null,h("code",{style:{overflowWrap:"anywhere"}},result.outputFile)),button("打开结果文件",open,busy)),
          error&&h("p",{role:"alert"},error));
      }));
      ctx.slots.inject("main", () => ctx.slots.register({name:"main", key:panelId, inject:() => ({api})}, Panel));
    }
    return {inject:["slots","connection","sessions","uiWorkspace","layout"], apply};
  },
});
