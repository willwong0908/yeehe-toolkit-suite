window.__ModuleLoader__.load({
  id:"@yeehe/dsh-review",
  factory(require) {
    const R=require("react"),h=R.createElement,{useEffect,useState,useRef}=R;
    const labels={issue:"不通过",clean:"通过"};
    const css=`
      .yr{font:inherit;color:inherit;overflow-wrap:anywhere}.yr *{box-sizing:border-box}.yr section,.yr article,.yr details{margin:12px 0}
      .yr h2,.yr h3,.yr h4{font-weight:650;margin:10px 0;font-size:1.04em}.yr p{margin:6px 0;white-space:pre-wrap}
      .yr small{color:var(--dsw-alias-label-secondary,currentColor)}.yr .actions{display:flex;flex-wrap:wrap;gap:7px;align-items:center;margin:8px 0}
      .yr input,.yr textarea,.yr select,.yr button{font:inherit;color:inherit;background:var(--dsw-alias-bg-base,Canvas);border:1px solid color-mix(in srgb,currentColor 25%,transparent);border-radius:7px;padding:6px 9px;min-width:0}
      .yr input,.yr textarea{width:100%}.yr textarea{resize:vertical;min-height:52px}.yr label{display:grid;gap:3px;min-width:0;font-size:.92em;margin:7px 0}
      .yr button,.yr summary{cursor:pointer}.yr button:disabled{opacity:.48;cursor:default}.yr .primary{font-weight:650;color:var(--dsw-alias-bg-base,Canvas);background:var(--dsw-alias-label-primary,CanvasText)}
      .yr .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:8px}
      .yr article,.yr fieldset{border:1px solid color-mix(in srgb,currentColor 20%,transparent);border-radius:9px;padding:12px;margin:10px 0}
      .yr details>summary{font-weight:600}.yr .minus,.yr .plus{padding:6px 8px;border-inline-start:3px solid;margin:6px 0}
      .yr .minus{border-color:#cf4556;background:color-mix(in srgb,#cf4556 12%,transparent)}.yr .plus{border-color:#2d9c65;background:color-mix(in srgb,#2d9c65 13%,transparent)}
      .yr del,.yr ins{font-weight:650}.yr pre{white-space:pre-wrap;font:inherit}.yr [role=alert]{color:var(--dsw-alias-label-danger,#b64c43)}
      .yr [data-outcome]{--outcome:#858994;border-inline-start:3px solid var(--outcome)}
      .yr [data-outcome="clean"]{--outcome:#28916b}.yr [data-outcome="issue"],.yr [data-outcome="failed"]{--outcome:#c74b58}
      .yr .outcome{background:color-mix(in srgb,var(--outcome) 14%,transparent);border-radius:4px;padding:2px 6px;display:inline-block}
      .yr .outcome:before{content:"";display:inline-block;background:var(--outcome);inline-size:7px;block-size:7px;border-radius:50%;margin-inline-end:5px}
      .yr .yr-import[open]{display:flex;flex-direction:column;gap:12px;width:min(540px,94vw);height:min(540px,calc(100dvh - 24px));max-height:calc(100dvh - 24px);margin:auto;padding:16px 20px 0;border:1px solid color-mix(in srgb,currentColor 22%,transparent);border-radius:12px;background:var(--dsw-alias-bg-base,Canvas);color:var(--dsw-alias-label-primary,CanvasText);overflow:hidden}
      .yr .yr-import::backdrop{background:#0006}.yr .yr-import h3,.yr .yr-import label{margin:0}.yr .yr-import select{width:100%}
      .yr-import .yr-rules{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain}.yr-import .yr-rule{display:flex;align-items:flex-start;gap:8px;padding:8px 2px}
      .yr-import .yr-rule input{width:auto;margin-top:3px;flex:none}.yr-import footer{display:flex;gap:8px;align-items:center;padding:12px 0;border-top:1px solid color-mix(in srgb,currentColor 20%,transparent)}.yr-import footer small{margin-inline-end:auto}
    `;
    const button=(text,click,disabled=false,primary=false)=>h("button",{type:"button",onClick:click,disabled,className:primary?"primary":undefined},text);
    const op=(value,text=value)=>h("option",{key:value,value},text);
    const field=(label,control)=>h("label",null,label,R.cloneElement(control,{"aria-label":label}));
    const input=(value,set,placeholder="")=>h("input",{value,onChange:e=>set(e.target.value),placeholder});
    const area=(value,set,placeholder="")=>h("textarea",{value,onChange:e=>set(e.target.value),placeholder});
    function useAction(){
      const [busy,setBusy]=useState(false),[error,setError]=useState(""),mounted=useRef(true),lock=useRef(false);
      useEffect(()=>{mounted.current=true;return()=>{mounted.current=false}},[]);
      async function act(fn){
        if(lock.current)return;
        lock.current=true;setError("");setBusy(true);
        try{return await fn()}catch(e){if(mounted.current)setError(e.message||"操作失败")}
        finally{lock.current=false;if(mounted.current)setBusy(false)}
      }
      return {busy,act,error};
    }
    function Difference({before,after}) {
      if(!after||after===before)return h("p",null,"译文 · "+before);
      const left=Array.from(before),right=Array.from(after);
      let front=0,tail=0;
      while(front<left.length&&front<right.length&&left[front]===right[front])front++;
      while(tail<left.length-front&&tail<right.length-front&&left[left.length-tail-1]===right[right.length-tail-1])tail++;
      const change=(text,element)=>[text.slice(0,front).join(""),h(element,{key:element},text.slice(front,text.length-tail).join("")),text.slice(text.length-tail).join("")];
      return h(R.Fragment,null,h("p",{className:"minus"},"− 原译文　",...change(left,"del")),h("p",{className:"plus"},"+ 修改建议　",...change(right,"ins")));
    }
    function ResultRow({row,taskId,call,sendAgent,onIgnored}) {
      const [editingReason,setEditingReason]=useState(false),[asking,setAsking]=useState(false);
      const [reason,setReason]=useState(""),[question,setQuestion]=useState(""),{act,busy,error}=useAction();
      const location=[row.source_file,row.sheet_name,row.row_number?"第 "+row.row_number+" 行":row.segment_id].filter(Boolean).join(" · ");
      const ignored=row.feedback?.decision==="disagree";
      function saveIgnore(value){
        return act(async()=>{
          const receipt=await call("ignore",{taskId,resultId:row.id,reason:value});
          setEditingReason(false);
          await onIgnored(receipt,location);
        });
      }
      function toggleReason(){
        if(!editingReason)setReason(ignored?row.feedback.reason||"":"");
        setEditingReason(!editingReason);setAsking(false);
      }
      return h("article",{"data-outcome":row.kind},h("small",null,location),h("h3",null,
        labels[row.kind]?h("span",{className:"outcome"},labels[row.kind]):"未生成结论",
        (row.issue_type?" · "+row.issue_type:""),ignored&&h("small",null," · 已忽略")),
        row.source_text&&h("p",null,"原文 · "+row.source_text),
        h(Difference,{before:row.target_text||"",after:row.suggestion||""}),
        h("p",null,row.issue||row.error_message),
        ignored&&row.original_judgment&&h("details",null,h("summary",null,"查看 AI 原判定"),
          h("p",null,["不通过",row.original_judgment.issue_type,row.original_judgment.issue].filter(Boolean).join(" · ")),
          row.original_judgment.suggestion&&h(Difference,{before:row.target_text||"",after:row.original_judgment.suggestion})),
        row.feedback?.reason&&h("small",null,(ignored?"忽略原因":"反馈原因")+" · "+row.feedback.reason),
        h("div",{className:"actions"},row.has_issue&&!ignored&&!editingReason&&button("忽略",()=>saveIgnore(""),busy),
          (row.has_issue||ignored)&&button(editingReason?"取消填写":ignored?(row.feedback.reason?"修改原因":"补充原因"):"填写忽略原因",toggleReason,busy),
          button(asking?"收起追问":"追问",()=>{setAsking(!asking);setEditingReason(false)},busy)),
        editingReason&&h("div",null,field("忽略原因",area(reason,setReason,"例如：本项目的技能名保留英文")),
          button(ignored?"保存原因":"忽略并保存原因",()=>saveIgnore(reason.trim()),busy||!reason.trim(),true)),
        asking&&h("div",null,field("关于这一条的问题",area(question,setQuestion,"例如：为什么这里需要改？")),
          button("发送到当前项目对话",()=>act(async()=>{
            await sendAgent("请用 yeehe_review_anchor 读取 taskId="+taskId+"、resultId="+row.id+"。问题："+question.trim());
            setQuestion("");setAsking(false);
          }),busy||!question.trim(),true)),
        error&&h("p",{role:"alert"},error));
    }
    function Report(props){
      const {reportId:id,rpc,sendAgent}=props;
      const [data,setData]=useState(null),[offset,setOffset]=useState(0),[output,setOutput]=useState("");
      const [kind,setKind]=useState("all"),[notice,setNotice]=useState(""),epoch=useRef(0),heading=useRef(null);
      const {act,busy,error}=useAction();
      const call=(op,args={})=>rpc("review",{op,...args});
      async function reload(){
        const request=++epoch.current;
        try{const page=await call("report",{taskId:id,offset,limit:15,kind});
          if(request===epoch.current){
            setData({...page,kind});
            if(offset&&offset>=page.filteredTotal)setOffset(Math.max(0,Math.floor((page.filteredTotal-1)/15)*15));
          }
        }catch(e){if(request===epoch.current)setData({error:e.message})}
      }
      useEffect(()=>{
        void reload();
        const updated=e=>{if(e.detail===props.sessionId)void reload()};
        window.addEventListener("yeehe-review:feedback",updated);
        return()=>{epoch.current++;window.removeEventListener("yeehe-review:feedback",updated)}
      },[id,offset,kind,props.sessionId]);
      function go(next){setOffset(next);heading.current?.scrollIntoView({block:"start"})}
      async function onIgnored(receipt,location){
        const status=!receipt.changed?"此条反馈已保存":receipt.learningSubmitted?"已保存反馈，已提交自动学习":
          !receipt.learningEnabled?"已保存反馈，自动学习已关闭":receipt.caseOnly?"已忽略，仅记录本条":"已保存反馈";
        setNotice([location,status,receipt.exportWarning].filter(Boolean).join(" · "));
        notifyLearning(props.sessionId);await reload();
      }
      const current=data?.id===id&&data.kind===kind&&data.offset===offset;
      return h("div",{className:"yr"},h("style",null,css),h("h2",{ref:heading},"审校报告"),
        notice&&h("p",{role:"status"},notice),
        h(LearningActivity,{rpc,sessionId:props.sessionId,taskId:id}),
        data?.error&&h("p",{role:"alert"},data.error),
        data?.counts&&h(R.Fragment,null,h("p",null,Object.entries(labels).map(([k,label])=>label+" "+(data.counts[k]||0)).join("　")),
          data.counts.failed>0&&h("p",{role:"status"},"有 "+data.counts.failed+" 条请求失败，未生成结论。"),
          h("small",null,"已处理 "+data.processed+" / "+data.expected+" 条"),
          h("div",{className:"actions"},button("导出 Excel",()=>act(async()=>setOutput((await call("export",{taskId:id})).outputFile)),busy||!data.total||!["completed","completed_with_errors","failed"].includes(data.status),true),button("刷新",()=>act(reload),busy)),
          output&&h("p",{role:"status"},"已保存至工作区 · "+output),
          field("筛选结果",h("select",{value:kind,onChange:e=>{setKind(e.target.value);setOffset(0)}},op("all","全部结果"),...Object.entries(labels).map(([value,label])=>op(value,label)),op("ignored","已忽略的条目"))),
          current?data.rows.length?data.rows.map(row=>h(ResultRow,{key:row.id,row,taskId:id,call,sendAgent,onIgnored})):h("p",{role:"status"},"没有符合条件的条目"):null,
          current&&data.filteredTotal>15&&h("div",{className:"actions"},button("首页",()=>go(0),offset===0),button("上一页",()=>go(Math.max(0,offset-15)),offset===0),h("small",null,"第 "+(offset+1)+"–"+Math.min(data.filteredTotal,offset+15)+" 条"),button("下一页",()=>go(offset+15),offset+15>=data.filteredTotal))),
        error&&h("p",{role:"alert"},error));
    }
    function LegacyImport({call,refresh,sessionId,existing,disabled,pickFolder}) {
      const [sources,setSources]=useState(null),[key,setKey]=useState(""),[open,setOpen]=useState(false);
      const [record,setRecord]=useState(null),[chosen,setChosen]=useState([]),[message,setMessage]=useState(""),[issue,setIssue]=useState("");
      const dialog=useRef(null),scan=useRef(0);
      const {act,busy,error}=useAction();
      const sourceKey=s=>JSON.stringify([s.directory,s.id]);
      const source=sources?.find(s=>sourceKey(s)===key);
      function sourceLabel(s){
        const label=s.title+" · "+s.ruleCount+" 条 · "+s.updated.slice(0,10);
        return sources.some(v=>v!==s&&v.title===s.title&&v.directory!==s.directory)
          ?label+" · "+s.directory.replace(/[\\/](?:program[\\/])?output[\\/]ai_review[\\/]data[\\/]app\.sqlite3$/i,""):label;
      }
      const present=r=>existing.some(current=>current.id===r.id||current.text.trim()===r.text.trim());
      const available=(record?.rules||[]).filter(r=>!present(r)).map(r=>r.id);
      const checked=chosen.filter(id=>available.includes(id));
      async function discover(directory){
        const generation=++scan.current;
        setIssue("");
        try{
          const {sessions}=await call("legacyRuleSources",directory?{directory}:{});
          if(generation!==scan.current)return;
          setSources(old=>directory?[...sessions,...(old||[]).filter(s=>!sessions.some(v=>sourceKey(v)===sourceKey(s)))]:sessions);
          if(directory&&!sessions.length)setIssue("所选目录没有包含规范的旧项目。");
          if(sessions.length===1)setKey(sourceKey(sessions[0]));
        }catch(e){if(generation===scan.current){setIssue(e.message);setSources(old=>old||[])}}
      }
      useEffect(()=>{void discover();return()=>{scan.current++}},[sessionId]);
      R.useLayoutEffect(()=>{if(open){const el=dialog.current;el.showModal();return()=>el.close()}},[open]);
      useEffect(()=>{
        let live=true;
        setRecord(null);setChosen([]);
        if(open&&source)call("legacyRules",{directory:source.directory,oldSessionId:source.id}).then(value=>{
          if(live){setRecord(value);setChosen(value.rules.filter(r=>!present(r)).map(r=>r.id))}
        }).catch(e=>{if(live)setIssue(e.message)});
        return()=>{live=false};
      },[open,key]);
      async function apply(){
        const result=await call("importLegacyRules",{directory:source.directory,oldSessionId:source.id,sourceVersion:record.version,ids:checked});
        setOpen(false);setMessage("已从「"+source.title+"」导入 "+result.added+" 条规范"+(result.skipped?"，跳过 "+result.skipped+" 条重复规范":""));
        await refresh();
      }
      return h("section",null,button("从旧版导入规范",()=>{setOpen(true);setMessage("")},disabled),
        sources?.length>0&&h("p",null,h("small",null,"已找到 "+sources.length+" 个含规范的旧项目")),
        message&&h("p",{role:"status"},message),
        open&&h("dialog",{ref:dialog,className:"yr-import","aria-label":"从旧版导入规范",onCancel:e=>{e.preventDefault();if(!busy)setOpen(false)}},
          h("h3",null,"从旧版导入规范"),
          sources?.length?field("旧版项目",h("select",{value:key,disabled:busy,onChange:e=>{setIssue("");setKey(e.target.value)}},
            op("","选择旧版项目"),...sources.map(s=>op(sourceKey(s),sourceLabel(s))))):
            h("p",{role:"status"},sources?"未找到含规范的旧项目，可以选择旧版工具合集所在的文件夹。":"正在查找旧版项目…"),
          h("div",{className:"actions"},button("选择旧版文件夹…",()=>act(async()=>{const dir=await pickFolder();if(dir)await discover(dir)}),busy),
            available.length>1&&button(checked.length===available.length?"取消全选":"全选规范",()=>setChosen(checked.length===available.length?[]:available),busy)),
          h("div",{className:"yr-rules"},source&&!record&&!issue&&h("p",{role:"status"},"正在读取规范…"),
            record?.rules.map(rule=>h("label",{className:"yr-rule",key:rule.id},
              h("input",{type:"checkbox",disabled:busy||present(rule),checked:chosen.includes(rule.id)&&!present(rule),
                onChange:e=>{const checked=e.target.checked;setChosen(values=>checked?[...values,rule.id]:values.filter(id=>id!==rule.id))}}),
              h("span",null,rule.text,present(rule)&&h("small",null," · 当前项目已有")))),
            (issue||error)&&h("p",{role:"alert"},issue||error)),
          h("footer",null,h("small",null,"已选 "+checked.length+" 条"),button("取消",()=>setOpen(false),busy),
            button("导入规范",()=>act(apply),busy||!record||!checked.length,true))));
    }
    const notifyLearning=sessionId=>window.dispatchEvent(new CustomEvent("yeehe-review:learning",{detail:sessionId}));
    function LearningQuestion({question,call,completed,enabled}) {
      const [custom,setCustom]=useState(false),[text,setText]=useState("");
      const {act,busy,error}=useAction();
      function answer(args){return act(async()=>{await call("answerLearning",{questionId:question.id,...args});await completed()})}
      return h("fieldset",null,h("legend",null,"确认学习范围"),h("p",null,question.prompt),
        (question.examples||[]).map((ex,i)=>h("p",{key:i},[ex.source,ex.target].filter(Boolean).join(" → "))),
        h("div",{className:"actions"},...question.options.map((x,i)=>h("button",{type:"button",key:i,disabled:busy||!enabled,
          onClick:()=>x.requires_reason?setCustom(true):answer({option:i})},x.label)),
          !question.options.some(x=>x.requires_reason)&&button("自行输入",()=>setCustom(true),busy||!enabled)),
        custom&&h("div",null,field("补充原因",h("textarea",{autoFocus:true,value:text,maxLength:2000,onChange:e=>setText(e.target.value)})),
          button("提交说明",()=>answer({text:text.trim()}),busy||!text.trim()||!enabled,true)),
        !enabled&&h("small",null,"开启审校规范中的「自动学习」后可回答。"),error&&h("p",{role:"alert"},error));
    }
    function PendingQuestions({questions,enabled,call,completed}){
      if(!questions?.length)return null;
      return h("section",{"aria-label":"待确认的学习问题"},h("h3",null,"待确认的学习问题 · "+questions.length),
        ...questions.map(q=>h(LearningQuestion,{key:q.id,question:q,enabled,call,completed})));
    }
    function LearningActivity({rpc,sessionId,taskId}){
      const [activity,setActivity]=useState(null),[error,setError]=useState("");
      const call=(op,args={})=>rpc("review",{op,...args});
      useEffect(()=>{
        let active=true,timer,request=0,feedbackRevision=0;
        async function check(){
          const generation=++request;
          clearTimeout(timer);
          try {
            if(!document.hidden){
              const result=await call("learningActivity",{taskId});
              if(active&&generation===request){
                setActivity(result);setError("");
                if(result.feedbackRevision!==feedbackRevision){
                  feedbackRevision=result.feedbackRevision;
                  window.dispatchEvent(new CustomEvent("yeehe-review:feedback",{detail:sessionId}))
                }
              }
            }
          } catch(e){if(active&&generation===request)setError(e.message)}
          if(active&&generation===request)timer=setTimeout(check,6000)
        }
        const onEvent=e=>{if(e.detail===sessionId)check()};
        const onVisible=()=>{if(!document.hidden)check()};
        check();window.addEventListener("yeehe-review:learning",onEvent);document.addEventListener("visibilitychange",onVisible);
        return ()=>{active=false;clearTimeout(timer);window.removeEventListener("yeehe-review:learning",onEvent);document.removeEventListener("visibilitychange",onVisible)};
      },[sessionId,taskId]);
      const latest=activity?.latest;
      if(!latest&&!error)return null;
      const status={queued:"已加入学习队列",running:"正在分析反馈",completed:"最近一次反馈已处理",failed:"学习失败"};
      return h("section",{className:"yr yr-learning"},h("style",null,css),
        error&&h("p",{role:"alert"},error),
        latest&&h("p",{role:"status"},(status[latest.status]||"反馈等待确认")+" · 当前审校规范 v"+activity.version),
        latest?.status==="failed"&&h("p",{role:"alert"},latest.error," 可在「审校规范」中重试。"));
    }
    function History({history,call,busy,restore}){
      const [version,setVersion]=useState(null),[data,setData]=useState(null),ref=useRef(0);
      const {act,busy:reading,error}=useAction();
      async function open(v){
        const n=++ref.current;
        if(v===version){setVersion(null);return}
        setVersion(v);setData(null);
        await act(async()=>{const result=await call("memoryRevision",{version:v});if(n===ref.current)setData(result)})
      }
      function changed(title,rules){
        return h("section",null,h("h4",null,title),...rules.map(rule=>h("article",{key:rule.id},h("p",null,rule.text),
          ...[["目标语种","target_language"],["适用范围","scope"],["判断依据","principle"],["边界","boundary"]]
            .filter(([,key])=>rule[key]).map(([label,key])=>h("small",{key,style:{display:"block"}},label+" · "+rule[key])),
          rule.few_shot&&h("p",null,rule.few_shot.source_text+" → "+rule.few_shot.target_text))));
      }
      return h("details",null,h("summary",null,"版本历史 · "+history.length),
        !history.length&&h("p",null,"暂无历史版本"),
        ...history.map(r=>h("div",{key:r.version},button("v"+r.version+" · "+r.reason,()=>open(r.version),busy||reading),
          version===r.version&&h("div",null,!data?h("small",null,"正在读取…"):data.comparison?
            h(R.Fragment,null,changed("整理前",data.comparison.before),changed("整理后",data.comparison.after)):
            data.rules.length?data.rules.map(rule=>h("p",{key:rule.id},rule.text)):h("small",null,"该版本没有规范")))),
        !!history.length&&button("恢复上一版",restore,busy),error&&h("p",{role:"alert"},error));
    }
    function ProjectRuleReceipt({phase,block,revoke}){
      const {act,busy,error}=useAction();
      const [undone,setUndone]=useState(false);
      if(phase!=="result")return h("span",{role:"status"},"正在处理项目审校规则…");
      const text=(block.content||[]).filter(item=>item.type==="text").map(item=>item.text).join("\n");
      if(block.isError)return h("span",{role:"alert"},text||"项目审校规则操作失败");
      let result;
      try{result=JSON.parse(text)}catch{return h("span",null,text)}
      const canUndo=result.state==="saved"&&result.projectId&&result.ruleId&&Number.isSafeInteger(result.ruleVersion);
      return h("div",{className:"yr"},h("style",null,css),h("div",{className:"actions"},
        h("span",{role:"status"},undone?"规则已撤销，下次审校生效。":result.receipt||text),
        canUndo&&!undone&&button("撤销",()=>act(async()=>{
          await revoke(result.projectId,result.ruleId,result.ruleVersion);
          setUndone(true);notifyLearning(result.projectId)
        }),busy)),error&&h("p",{role:"alert"},error));
    }
    function Manage({rpc,sessionId,pickLegacyFolder}){
      const call=(op,args={})=>rpc("review",{op,...args});
      const [memory,setMemory]=useState(null),[draft,setDraft]=useState(null);
      const editVersion=useRef(0),readEpoch=useRef(0);
      const [message,setMessage]=useState("");
      const {act,busy,error}=useAction();
      const load=async()=>{const generation=++readEpoch.current,v=await call("memory");if(generation===readEpoch.current)setMemory(v)};
      useEffect(()=>{act(load)},[sessionId]);
      const working=memory?.events.some(e=>e.status==="queued"||e.status==="running");
      useEffect(()=>{
        let timer,live=true;
        const read=async()=>{
          clearTimeout(timer);
          try{if(live&&!document.hidden)await load()}catch(e){if(live)setMessage(e.message)}
          if(live&&working)timer=setTimeout(read,1600)
        };
        const changed=e=>{if(e.detail===sessionId)read()};
        if(working)timer=setTimeout(read,700);
        window.addEventListener("yeehe-review:learning",changed);
        window.addEventListener("yeehe-review:feedback",changed);
        window.addEventListener("focus",read);
        return ()=>{live=false;clearTimeout(timer);readEpoch.current++;window.removeEventListener("yeehe-review:learning",changed);window.removeEventListener("yeehe-review:feedback",changed);window.removeEventListener("focus",read)}
      },[sessionId,working]);
      const edit=(id,patch)=>setDraft(rows=>rows.map(r=>r.id===id?{...r,...patch}:r));
      async function changeOption(key,val){
        const previous=memory.options[key];
        const display=value=>setMemory(m=>({...m,options:{...m.options,[key]:value}}));
        display(val);
        try{await call("options",{options:{[key]:val}});notifyLearning(sessionId)}
        catch(e){display(previous);throw e}
      }
      return h("section",{className:"yr",style:{padding:"4px 16px 18px"}},h("style",null,css),
        memory?h(R.Fragment,null,
          ...[["learning_enabled","自动学习"],["cache_enabled","复用无问题条目的缓存"]].map(([key,title])=>
            h("label",{key,style:{display:"flex",gap:8,alignItems:"center"}},h("input",{type:"checkbox",style:{width:"auto"},checked:!!memory.options[key],disabled:busy,
              onChange:e=>{const val=e.target.checked;act(()=>changeOption(key,val))}}),title)),
          !!memory.projectRules?.length&&h("section",null,h("h3",null,"从对话记住的项目规则"),
            ...memory.projectRules.map(rule=>h("article",{key:rule.id},h("p",null,rule.text),
              button("撤销",()=>act(async()=>{
                await call("revokeProjectRule",{id:rule.id,expectedRuleVersion:rule.updatedVersion});
                await load();setMessage("已撤销，下次审校生效。")
              }),busy)))),
          h("h3",null,"审校规范 · v"+memory.version),!memory.rules.length&&h("p",null,"暂无从报告或历史项目学到的规范。"),
          h(LegacyImport,{call,refresh:load,sessionId,existing:memory.rules,disabled:busy||!!draft,pickFolder:pickLegacyFolder}),
          working&&h("p",{role:"status"},"正在根据反馈更新规范…"),
          h(PendingQuestions,{questions:memory.questions,enabled:memory.options.learning_enabled,call,
            completed:()=>notifyLearning(sessionId)}),
          ...(draft||memory.rules).map(rule=>h("article",{key:rule.id},h("small",null,[rule.active?"使用中":"候选",rule.manual_edited?"手动编辑":""].filter(Boolean).join(" · ")),
            draft?h(R.Fragment,null,field("规范",area(rule.text,x=>edit(rule.id,{text:x}))),
              field("案例原文",input(rule.few_shot?.source_text||"",x=>edit(rule.id,{few_shot:{...rule.few_shot,source_text:x}}))),
              field("案例译文",input(rule.few_shot?.target_text||"",x=>edit(rule.id,{few_shot:{...rule.few_shot,target_text:x}})))):
              h(R.Fragment,null,h("p",null,rule.text),rule.few_shot&&h("div",null,h("small",null,"案例"),h("p",null,rule.few_shot.source_text),h("p",null,rule.few_shot.target_text))))),
          memory.rules.length>0&&h("div",{className:"actions"},draft?h(R.Fragment,null,button("取消编辑",()=>setDraft(null),busy),
            button("保存规范",()=>act(async()=>{await call("editMemory",{version:editVersion.current,edits:draft});setDraft(null);await load();setMessage("已保存规范")}),busy,true)):
            button("编辑规范与案例",()=>{editVersion.current=memory.version;setDraft(memory.rules);setMessage("")},busy)),
          h(History,{key:memory.version,history:memory.history,call,busy:busy||!!draft,restore:()=>act(async()=>{await call("restoreMemory",{version:memory.version});await load();setMessage("已恢复上一版规范")})}),
          ...(memory.events||[]).filter(e=>e.status==="failed").map(e=>h("div",{key:e.id},h("p",null,e.error||"学习未完成"),
            button("重试学习",()=>act(async()=>{await call("retryLearning",{eventId:e.id});await load();setMessage("已提交学习重试")}),busy||!memory.options.learning_enabled))),
          h("p",null,"将填好 agree/disagree 的结果表拖入本项目对话并发送，即可导入反馈。")
        ):busy?h("p",{role:"status"},"正在读取规范…"):button("重新读取规范",()=>act(load)),
        message&&h("p",{role:"status"},message),error&&h("p",{role:"alert"},error));
    }
    function ImportHistory({rpc,pickFolder,done}){
      const [sources,setSources]=useState(null),[key,setKey]=useState("");
      const [allowed,setAllowed]=useState(true);
      const {act,busy,error}=useAction();
      const sourceKey=s=>JSON.stringify([s.directory,s.id]);
      const selected=sources?.find(s=>sourceKey(s)===key);
      useEffect(()=>{let active=true;act(async()=>{
        const result=await rpc("review",{op:"legacyDiscover"});
        if(active){setSources(result.sessions);setAllowed(result.canMigrate)}
      });return()=>{active=false}},[]);
      async function browse(){
        const directory=await pickFolder();
        if(!directory)return;
        const result=await rpc("review",{op:"legacyList",directory});
        setSources(result.sessions);setKey("");
      }
      if(!allowed)return h("p",null,"当前项目已有记录。要迁移整个旧会话，请新建一个空白审校项目。");
      return h(R.Fragment,null,h("p",null,"将所选旧会话的任务、报告和规范迁移至空白项目。"),
        !!sources?.length&&field("要迁移的旧会话",h("select",{value:key,onChange:e=>setKey(e.target.value)},
          op("","选择旧会话"),...sources.map(s=>op(sourceKey(s),s.title+" · "+s.updated.slice(0,10))))),
        sources&&!sources.length&&h("small",null,"未找到可迁移的旧会话。"),
        h("div",{className:"actions"},button("选择旧版文件夹…",()=>act(browse),busy),
          button("迁移完整会话",()=>act(async()=>{await rpc("review",{op:"legacyImport",directory:selected.directory,oldSessionId:selected.id});await done()}),busy||!selected)),
        error&&h("p",{role:"alert"},error));
    }
    function TaskList({rpc,openReport,pickLegacyFolder}){
      const [tasks,setTasks]=useState(null);
      const [migrating,setMigrating]=useState(false);
      const {act,busy,error}=useAction();
      const load=async()=>setTasks((await rpc("review",{op:"status"})).tasks);
      useEffect(()=>{act(load)},[]);
      return h("section",{className:"yr",style:{padding:"4px 16px 18px"}},h("style",null,css),
        button("刷新",()=>act(load),busy),tasks?.length===0&&h("p",null,"暂无审校任务"),
        tasks?.length===0&&h("details",{onToggle:e=>setMigrating(e.currentTarget.open)},h("summary",null,"迁移旧版审校历史"),
          migrating&&h(ImportHistory,{rpc,pickFolder:pickLegacyFolder,done:load})),
        ...(tasks||[]).map(t=>h("article",{key:t.id},h("strong",null,t.target_language),h("p",null,t.completed_count+" / "+t.total_count+" 条 · "+({completed:"完成",completed_with_errors:"部分失败",failed:"失败",running:"审校中",pending:"等待开始",recovering:"重试中"})[t.status]),
          button("打开报告",()=>openReport({id:t.id}),!t.completed_count))),error&&h("p",{role:"alert"},error));
    }
    function Panel(p){return p.view==="learning"?null:p.view==="tasks"?h(TaskList,p):h(Manage,p)}
    return {inject:["slots","uiWorkspace","connection"],apply(ctx) {
      const pickLegacyFolder=()=>globalThis.__DSH_DIRECTORY_PICKER__?.pick()??ctx.uiWorkspace.pickDirectory();
      async function revoke(sessionId,id,expectedRuleVersion){
        const response=await ctx.connection.rpc.call("/api","yeehe/review",{op:"revokeProjectRule",sessionId,id,expectedRuleVersion});
        if(!response.ok)throw Error(response.error?.message||"撤销失败，请重试。")
      }
      ctx.slots.inject("tool.call.toolview",()=>ctx.slots.register({name:"tool.call.toolview",key:"yeehe_project_rule"},
        props=>h(ProjectRuleReceipt,{key:props.callId,...props,revoke})));
      for(const [slot,Component] of [["yeehe.workbench.tool",Panel],["yeehe.workbench.report",Report]]){
        ctx.slots.inject(slot,()=>ctx.slots.register({name:slot,id:"review"},props=>h(Component,{key:props.sessionId+"-"+(props.reportId||""),pickLegacyFolder,...props})));
      }
    }};
  },
});

