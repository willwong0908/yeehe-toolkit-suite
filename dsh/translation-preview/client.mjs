window.__ModuleLoader__.load({
  id:"@yeehe/dsh-translation-preview",
  factory(require) {
    const React=require("react")
    const {createElement:h, useEffect, useState, useRef}=React
    const openEvent="yeehe.translation.workflow"
    const workflowViews=new Map()
    const viewListeners=new Set()
    function subscribeView(listener){viewListeners.add(listener);return ()=>viewListeners.delete(listener)}
    function useWorkflowView(sessionId){
      return React.useSyncExternalStore(subscribeView,()=>workflowViews.get(sessionId)||"home")
    }
    function showWorkflowView(sessionId,view){
      if((workflowViews.get(sessionId)||"home")===view)return
      if(view==="home")workflowViews.delete(sessionId)
      else workflowViews.set(sessionId,view)
      for(const notify of viewListeners)notify()
    }
    const css=`
      .ytp-root{--page:var(--dsw-alias-bg-base,Canvas);--ink:var(--dsw-alias-label-primary,CanvasText);--mut:var(--dsw-alias-label-secondary,color-mix(in srgb,var(--ink) 68%,var(--page)));--line:color-mix(in srgb,var(--ink) 18%,var(--page));--tint:color-mix(in srgb,var(--ink) 4%,var(--page));--ok:var(--dsw-alias-label-success,light-dark(#25654b,#9bd9b5));--warn:light-dark(#865317,#edc382);--bad:var(--dsw-alias-label-danger,light-dark(#ac3f39,#f7a29d));color:var(--ink);background:var(--page);font:inherit;font-size:13px;line-height:1.5;display:flex;flex-direction:column;height:100%;min-height:0;min-width:0;container-type:inline-size;text-align:start}
      .ytp-root *{box-sizing:border-box}.ytp-root :where(h2,h3,p){margin:0}.ytp-root h2{font-size:21px;font-weight:650;letter-spacing:-.035em;line-height:1.3}.ytp-root h3{font-size:14px;font-weight:650;line-height:1.4}.ytp-root strong{font-weight:620}.ytp-muted,.ytp-label{color:var(--mut)}
      .ytp-caption,.ytp-split,.ytp-file,.ytp-template,.ytp-rowmeta,.ytp-actions,.ytp-guide-actions{display:flex;align-items:center;gap:9px}.ytp-caption,.ytp-split,.ytp-rowmeta{justify-content:space-between}.ytp-caption{padding:16px 18px 9px}.ytp-caption span,.ytp-label,.ytp-root small{font-size:12px}
      .ytp-tabs{display:flex;padding:0 12px;border-bottom:1px solid var(--line);gap:2px;flex:none}.ytp-root button,.ytp-root :is(select,input,textarea){font:inherit;color:inherit}.ytp-root button{cursor:pointer;border:1px solid var(--line);border-radius:7px;background:var(--page);padding:6px 10px;line-height:1.42}.ytp-root button:hover:enabled{background:var(--tint);border-color:var(--mut)}.ytp-root button:disabled{opacity:.48;cursor:default}.ytp-root button.ytp-solid{color:var(--page);background:var(--ink);border-color:transparent;font-weight:610}.ytp-root button.ytp-solid:hover:enabled{color:var(--page);background:color-mix(in srgb,var(--ink) 85%,var(--page))}
      .ytp-root .ytp-tabs button{border:0;border-bottom:2px solid transparent;color:var(--mut);border-radius:0;background:transparent;padding:8px 9px;flex:auto;white-space:nowrap}.ytp-root .ytp-tabs [aria-current=page]{color:var(--ink);border-bottom-color:var(--ink);font-weight:620}.ytp-root button.ytp-link{color:var(--mut);border:0;background:transparent;text-decoration:underline;text-underline-offset:.2em;font-size:12px;padding:5px 2px}
      .ytp-root :is(button,select,input,textarea,summary):focus-visible{outline:2px solid var(--dsw-alias-focus-ring,light-dark(#6494b8,#8fb8dd));outline-offset:2px}.ytp-scroll{display:flex;flex:1 1 auto;flex-direction:column;gap:17px;min-height:0;overflow:auto;padding:20px 18px 36px;scrollbar-gutter:stable}.ytp-scroll>*{flex-shrink:0}.ytp-heading{display:grid;gap:7px}.ytp-root p,.ytp-target,.ytp-source,.ytp-shot,.ytp-filedesc{overflow-wrap:anywhere}
      .ytp-root :is(input:not([type=checkbox]),select,textarea){max-width:100%;width:100%;background:var(--page);border:1px solid var(--line);border-radius:6px;min-width:0;padding:6px 7px;line-height:1.45}.ytp-root :is(input,select,textarea):hover{border-color:var(--mut)}.ytp-root textarea{resize:vertical}.ytp-field,.ytp-filedesc,.ytp-section,.ytp-edit,.ytp-shot,.ytp-sync,.ytp-resourcecopy,.ytp-heading,.ytp-chat-tip{display:grid;gap:6px}.ytp-section,.ytp-edit{gap:11px}.ytp-file{padding-block:11px;border-block:1px solid var(--line)}.ytp-filedesc{flex:1;gap:1px}.ytp-fileicon,.ytp-colletter{color:var(--mut);font-family:ui-monospace,Consolas,monospace}.ytp-fileicon{font-size:24px}.ytp-actions,.ytp-template,.ytp-guide-actions{flex-wrap:wrap}.ytp-template{font-size:12px;gap:6px}.ytp-template span{color:var(--mut);margin-inline-end:auto}
      .ytp-map{border-top:1px solid var(--line)}.ytp-maprow{display:grid;grid-template-columns:minmax(84px,1fr) 65px minmax(72px,.8fr);align-items:center;gap:7px;padding:9px 0;border-bottom:1px solid var(--line)}.ytp-col{display:flex;gap:7px;align-items:baseline;min-width:0}.ytp-col strong{font-size:12px;overflow-wrap:anywhere}.ytp-colletter{font-size:11px}.ytp-maprow small{overflow-wrap:anywhere}.ytp-resource{display:flex;align-items:flex-start;gap:10px;padding-block:9px;border-bottom:1px solid var(--line);cursor:pointer}.ytp-resource input{width:16px;height:16px;margin:3px 0 0;accent-color:var(--ink)}.ytp-resourcecopy{gap:2px}.ytp-split select{width:auto}
      .ytp-sync,.ytp-chat-tip{padding:11px;border-inline-start:2px solid var(--line);background:var(--tint)}.ytp-guidetext,.ytp-source,.ytp-target,.ytp-before{white-space:pre-wrap}.ytp-shot,.ytp-translation{border-bottom:1px solid var(--line);padding-bottom:12px}.ytp-translation{display:grid;gap:7px}.ytp-rowmeta{font-size:12px}.ytp-target{font-size:15px}.ytp-source,.ytp-before{color:var(--mut)}.ytp-before{font-size:12px}.ytp-guide-actions{flex-wrap:wrap}.ytp-root details>summary{cursor:pointer}.ytp-demo,.ytp-evidence{color:var(--mut);font-size:12px}.ytp-root details[open]>:not(summary){margin-top:7px}.ytp-demo{border-top:1px solid var(--line);padding-top:10px}
      .ytp-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));border-block:1px solid var(--line);padding:12px 0}.ytp-metrics div{display:grid;gap:3px}.ytp-metrics strong{font-size:22px}.ytp-kept{color:var(--ok)}.ytp-attention,.ytp-caution{color:var(--warn)}.ytp-root .ytp-attention{padding-inline-start:9px;border-inline-start:2px solid currentColor}.ytp-error{color:var(--bad);overflow-wrap:anywhere}.ytp-message{color:var(--ok)}
      @container (max-width:335px){.ytp-caption{padding-inline:10px}.ytp-tabs{padding-inline:4px}.ytp-scroll{padding-inline:10px}.ytp-maprow{grid-template-columns:minmax(56px,1fr) 58px minmax(58px,.9fr)}.ytp-tabs button{padding-inline:4px}}
    `
    const el=(tag,cls,...children)=>h(tag,{className:cls},...children)
    const p=text=>el("p","ytp-muted",text)
    const button=(text,action,props={})=>h("button",{type:"button",onClick:action,...props},text)
    const primary=(text,fn,disabled)=>button(text,fn,{className:"ytp-solid",disabled})
    const actions=(...kids)=>el("div","ytp-actions",...kids)
    const field=(label,child)=>el("label","ytp-field",el("span","ytp-label",label),child)
    const option=(value,label=value)=>h("option",{key:value,value},label)
    const area=(label,value,onChange,rows=3)=>h("textarea",{"aria-label":label,value,onChange:e=>onChange(e.target.value),rows})
    const section=(title,...kids)=>el("section","ytp-section",h("h3",null,title),...kids)
    const subtitle=(title,description)=>el("header","ytp-heading",h("h2",null,title),p(description))
    const navButton=(label,fn)=>button(label,fn,{className:"ytp-link"})
    const langs=["简体中文","英语","葡萄牙语（巴西）"]
    function api(ctx,id,op,args={}) {
      return ctx.connection.rpc.call("/api","yeehe/translation-preview",{sessionId:id,op,...args}).then(result=>{
        if(!result.ok)throw Error(result.error?.message || "翻译样板暂时不可用")
        return result.value
      })
    }
    function navigate(sessionId, view,doc) {
      window.dispatchEvent(new CustomEvent(openEvent,{detail:{sessionId,view,doc}}))
    }
    function editInSidebar(sessionId) {
      window.dispatchEvent(new CustomEvent("yeehe.translation-preview:edit-guide",{detail:{sessionId}}))
    }
    const extras=`
      .ytp-root{height:auto;min-width:0;font-size:13px}.ytp-root .ytp-dialog{box-sizing:border-box;background:var(--page);color:var(--ink);border:1px solid var(--line);border-radius:14px;padding:22px;max-width:min(620px,92vw);width:620px;max-height:82vh;overflow:auto;margin:auto;box-shadow:0 12px 55px #0003}.ytp-dialog::backdrop{background:rgb(0 0 0 / 30%)}
      .ytp-dialog-body,.ytp-flow-body,.ytp-reader,.ytp-report-grid{display:grid;gap:12px}.ytp-dialog-header,.ytp-cardhead{display:flex;gap:10px;justify-content:space-between;align-items:baseline}.ytp-dialog-header{margin-bottom:12px}.ytp-dialog-header h2,.ytp-cardhead h2{margin:0;text-wrap:balance}.ytp-root .ytp-close{background:transparent;border:none;color:var(--mut);padding:4px 8px}.ytp-dialog .ytp-maprow{grid-template-columns:minmax(105px,1fr) minmax(72px,.65fr) minmax(95px,1fr)}
      .ytp-root .ytp-library-dialog[open]{display:flex;flex-direction:column;height:min(560px,calc(100dvh - 24px));max-height:calc(100dvh - 24px);padding:0;overflow:hidden}
      .ytp-library-dialog .ytp-dialog-header{flex:none;margin:0;padding:16px 20px 10px}
      .ytp-library-dialog .ytp-dialog-body{flex:1;min-height:0;display:flex;flex-direction:column;gap:0}
      .ytp-library-dialog .ytp-field{flex:none;padding:0 20px 10px}
      .ytp-library-dialog .ytp-resource-list{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable;padding:0 20px}
      .ytp-resource-list .ytp-resourcecopy{min-width:0;overflow-wrap:anywhere}.ytp-resource-list input[type=checkbox]{flex:none}
      .ytp-library-dialog .ytp-error{margin:0;padding:4px 20px;max-height:4em;overflow:auto}
      .ytp-library-dialog footer{flex:none;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:12px 20px;border-top:1px solid var(--line)}
      .ytp-library-dialog footer .ytp-actions{flex-wrap:nowrap}
      .ytp-shortcuts{display:flex;align-items:center;flex-wrap:wrap;gap:2px}
      .ytp-shortcuts button{appearance:none;border:0;border-radius:7px;background:transparent;padding:5px 7px;color:var(--dsw-alias-label-secondary,inherit);font:inherit;font-size:12px;line-height:18px;white-space:nowrap;cursor:pointer}
      .ytp-shortcuts button:hover{background:color-mix(in srgb,currentColor 8%,transparent);color:var(--dsw-alias-label-primary,inherit)}
      .ytp-shortcuts button[aria-expanded=true]{background:var(--dsw-alias-interactive-bg-hover,color-mix(in srgb,currentColor 8%,transparent));color:var(--dsw-alias-label-primary,inherit)}
      .ytp-shortcuts button:focus-visible{outline:2px solid var(--dsw-alias-focus-ring,Highlight);outline-offset:1px}
      .ytp-root[data-translation-flow]{flex:none;align-self:center;width:min(100%,840px);padding:8px clamp(12px,2.2vw,28px);box-sizing:border-box;margin-inline:auto}.ytp-card{padding:12px 2px;display:grid;gap:12px}.ytp-inline{min-width:0}.ytp-reader section{display:grid;gap:5px}.ytp-reader h4{margin:0;font-size:14px;line-height:1.5}.ytp-reader p{white-space:pre-wrap}.ytp-landing{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-block:4px 9px}.ytp-kicker{font-size:12px;color:var(--mut)}.ytp-actions{row-gap:6px}
      .ytp-root.ytp-editor{height:100%;padding:18px;overflow:auto}.ytp-note{padding:4px 0;color:var(--mut);font-size:12px}.ytp-guide-record{border-block-start:1px solid var(--line);padding-top:10px}.ytp-shot strong{line-height:1.4}
    `
    const guideCss=`
      .ytp-guide-heading{margin:0}
      .ytp-root button.ytp-guide-toggle{width:100%;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:3px 0;border:0;background:transparent;text-align:start;font:inherit}
      .ytp-root button.ytp-guide-toggle:hover:enabled{background:transparent}
      .ytp-guide-collapse{display:inline-flex;align-items:center;gap:7px;min-height:28px;padding:3px 10px;background:var(--tint);border:1px solid var(--line);border-radius:6px;color:var(--ink);font-size:12px;font-weight:500;line-height:1.4;letter-spacing:normal}
      .ytp-guide-collapse::after{content:"";width:6px;height:6px;border:solid currentColor;border-width:1.5px 1.5px 0 0;transform:translateY(2px) rotate(-45deg)}
      .ytp-guide-toggle:hover .ytp-guide-collapse,.ytp-guide-toggle:focus-visible .ytp-guide-collapse{border-color:var(--mut);background:var(--dsw-alias-interactive-bg-hover,var(--tint))}
      .ytp-style-prompt{line-height:1.75;white-space:pre-wrap;overflow-wrap:anywhere}
      .ytp-auto{padding:14px 0;border-block:1px solid var(--line);display:grid;gap:5px}
      .ytp-auto-line{display:flex;align-items:center;gap:10px;cursor:pointer;width:fit-content}
      .ytp-auto-line input{appearance:none;width:30px;height:18px;border-radius:10px;border:1px solid var(--mut);margin:0;padding:2px;background:var(--tint);cursor:pointer}
      .ytp-auto-line input::after{content:"";display:block;width:12px;height:12px;border-radius:50%;background:var(--mut)}
      .ytp-auto-line input:checked{background:var(--ink);border-color:var(--ink)}.ytp-auto-line input:checked::after{background:var(--page);transform:translateX(12px)}
      .ytp-disclosure>summary{color:var(--mut);cursor:pointer;min-height:26px;line-height:26px}
      .ytp-disclosure[open]>summary{color:var(--ink);font-weight:550}.ytp-disclosurebody{display:grid;gap:10px;padding:3px 0 7px 13px}
      .ytp-style-change,.ytp-comparison{display:grid;gap:3px}.ytp-style-change{padding-block:10px;border-bottom:1px solid var(--line);white-space:pre-wrap;overflow-wrap:anywhere}
    `
    function Shortcut({ctx,sessionId}) {
      const [active,setActive]=useState(null)
      const guideOpen=useWorkflowView(sessionId)==="guide"
      useEffect(()=>{
        let alive=true
        api(ctx,sessionId,"probe").then(r=>{if(alive)setActive(r)}).catch(()=>{})
        function update(event){if(event.detail.sessionId===sessionId)setActive(v=>v?{...v,memoq:event.detail.memoq}:v)}
        window.addEventListener('yeehe-translation-resources',update)
        return ()=>{alive=false;window.removeEventListener('yeehe-translation-resources',update)}
      },[ctx,sessionId])
      if(!active?.enabled)return null
      return h("span",{className:"ytp-shortcuts"},h("style",null,extras),
        ...[["tb","术语库"],["tm","记忆库"]].map(([view,label])=>
          button(active.memoq?.[view]?.length?label+" · "+(active.memoq[view].length===1?active.memoq[view][0].name:active.memoq[view].length+" 个"):label,()=>navigate(sessionId,view),{key:view,title:label})),
        button("风格指南",()=>navigate(sessionId,guideOpen?"home":"guide"),{id:"ytp-guide-trigger-"+sessionId,title:"风格指南","aria-expanded":guideOpen,"aria-controls":guideOpen?"ytp-guide-"+sessionId:undefined}))
    }

    function FileView({doc,draft,setDraft,run,goto,busy}) {
      const wb=doc.workbook, m=draft || doc.state.mapping
      const [templateNotice,setTemplateNotice]=useState("")
      const change=(column,role)=>{
        const targets=m.targets.filter(t=>t.column!==column)
        let source=m.source
        if(source.column===column && role!=="source")source={column:"",language:"简体中文"}
        if(role==="source")source={column,language:column==="C"?"简体中文":(m.targets.find(x=>x.column===column)?.language||"简体中文")}
        if(role==="target")targets.push({column,language:column==="E"?langs[2]:langs[1]})
        setDraft({source,targets})
      }
      const language=(column,value)=>setDraft({...m,source:m.source.column===column?{...m.source,language:value}:m.source,
          targets:m.targets.map(t=>t.column===column?{...t,language:value}:t)})
      return h(React.Fragment,null,
        p("选择原文、译文和对应语种。样板支持中译英和巴西葡语。"),
        el("div","ytp-file",el("span","ytp-fileicon","▤"),el("div","ytp-filedesc",h("strong",null,wb.fileName),p(wb.sheet+" · "+wb.rows.length+" 条文本")),navButton("打开原表",()=>run("openSource"))),
        el("div","ytp-template",h("span",null,"列映射模板"),button(doc.template?"套用模板":"尚无模板",()=>{setDraft(structuredClone(doc.template.mapping));setTemplateNotice("已套用项目模板")},{disabled:!doc.template||busy}),
          button("保存为模板",()=>run("saveTemplate",{mapping:m},()=>setTemplateNotice("模板已保存")),{disabled:busy})),
        templateNotice&&el("small","ytp-muted",templateNotice),
        el("div","ytp-map",...wb.columns.map(col=>{
          const lang=m.source.column===col.id?m.source:m.targets.find(t=>t.column===col.id)
          const role=m.source.column===col.id?"source":lang?"target":"info"
          return h("div",{className:"ytp-maprow",key:col.id},
            el("div","ytp-col",el("span","ytp-colletter",col.id),h("strong",null,col.label)),
            h("select",{value:role,"aria-label":col.id+" 列用途",onChange:e=>change(col.id,e.target.value)},option("info","参考列"),option("source","原文"),option("target","译文")),
            lang?h("input",{list:"ytp-languages","aria-label":col.id+" 列语种",value:lang.language,onChange:e=>language(col.id,e.target.value)}):el("small","ytp-muted","用于上下文"))
        })),
        h("datalist",{id:"ytp-languages"},...langs.map(x=>option(x))),
        section("文件概览",p(wb.overview.types.map(t=>t.kind+" "+t.count).join(" · ")),p("重点信息 · "+wb.overview.keywords.join("、")),doc.imported?.firstRow&&p("首条原文 · "+doc.imported.firstRow[2])),
        actions(primary("确认并应用映射",()=>run("mapping",{mapping:m},()=>{setDraft(null);goto("home")}),busy || !m.source.column || !m.targets.length)))
    }
    function ResourceView({ctx,sessionId,doc,kind,run,close,busy,errorView}) {
      const label=kind==="tb"?"术语库":"记忆库"
      const [query,setQuery]=useState("")
      const [chosen,setChosen]=useState(()=>(doc.memoq?.[kind]||[]).map(r=>r.id))
      const [catalog,setCatalog]=useState(null),[failure,setFailure]=useState(''),[attempt,retry]=useState(0),[limit,setLimit]=useState(60)
      useEffect(()=>{
        let active=true
        setFailure('');setCatalog(null)
        api(ctx,sessionId,'resourceCatalog',{kind}).then(rows=>{if(active)setCatalog(rows)})
          .catch(e=>{if(active)setFailure(e.message)})
        return ()=>{active=false}
      },[ctx,sessionId,kind,attempt])
      const list=(catalog||[]).filter(r=>(r.name+' '+r.project+' '+r.languages.join(' ')).toLowerCase().includes(query.trim().toLowerCase()))
      function toggle(id){setChosen(prev=>prev.includes(id)?prev.filter(v=>v!==id):[...prev,id])}
      return h(React.Fragment,null,
        field("搜索"+label,h("input",{type:"search",placeholder:"按库名、项目或语言搜索",autoFocus:true,value:query,onChange:e=>{setQuery(e.target.value);setLimit(60)}})),
        el("div","ytp-resource-list",
          failure?h("div",{role:"alert"},failure,button("重试",()=>retry(n=>n+1))):!catalog&&p("正在读取 memoQ 资源…"),
          ...list.slice(0,limit).map(r=>h("label",{key:r.id,className:"ytp-resource"},
          h("input",{type:"checkbox",checked:chosen.includes(r.id),onChange:()=>toggle(r.id)}),
          el("span","ytp-resourcecopy",h("strong",null,r.name),p([r.project,r.languages.join(kind==="tm"?" → ":"、"),r.modified.slice(0,10)].filter(Boolean).join(" · "))))),
          catalog&&!list.length&&p("没有匹配的"+label),list.length>limit&&button("显示更多",()=>setLimit(n=>n+60)),
          chosen.some(id=>catalog&&!catalog.some(r=>r.id===id))&&button("移除已失效的选择",()=>setChosen(ids=>ids.filter(id=>catalog.some(r=>r.id===id))))),
        errorView,
        h("footer",null,el("small","ytp-muted","已选 "+chosen.length+" 个"),
          actions(button("取消",close,{disabled:busy}),primary("应用",()=>run("resources",{kind,ids:chosen},next=>{window.dispatchEvent(new CustomEvent("yeehe-translation-resources",{detail:{sessionId,memoq:next.memoq}}));close()}),busy||(!catalog&&chosen.length>0)))))
    }

    function OptimizationDetails({result,learned,libraries}) {
      if(!result)return null
      const counts=result.counts || {}
      const added=new Set(result.added||[])
      const additions=(learned||[]).filter(item=>added.has(item.id))
      return h("details",{className:"ytp-disclosure","data-style-optimization":""},
        h("summary",null,"上次自动优化"),
        el("div","ytp-disclosurebody",
          p(!counts.cached?"本项目尚无上次译文可供对照。":!counts.matched?"本次没有匹配到确认稿。":
            "匹配 "+counts.matched+" 条已确认译文 · 新增 "+(counts.added||0)+" 条风格要求"),
          result.styleBefore!==undefined&&result.styleAfter!==undefined&&result.styleBefore!==result.styleAfter?
            el("div","ytp-style-change",el("small","ytp-muted","优化前"),h("p",null,result.styleBefore||"空"),
              el("small","ytp-muted","优化后"),h("p",null,result.styleAfter||"空")):
            additions.map(item=>h("p",{key:item.id},item.text)),
          ...(result.evidence||[]).map((v,i)=>h("article",{key:i,className:"ytp-style-change"},
            v.source&&h("strong",null,v.source),
            el("small","ytp-muted",[v.kind,v.language,libraries.find(l=>l.id===v.library)?.name].filter(Boolean).join(" · ")),
            v.before&&el("div","ytp-comparison",el("small","ytp-muted","上次译文"),h("p",null,v.before)),
            v.after&&el("div","ytp-comparison",el("small","ytp-muted","记忆库确认稿"),h("p",null,v.after)),
            v.reason&&p(v.reason)))))
    }
    function GuideRead({sessionId,doc,run,busy,edit,close}) {
      const guide=doc.state.guide
      const text=doc.effectiveStyle ?? guide.text
      return h("article",{id:"ytp-guide-"+sessionId,"data-guide-reader":"project",className:"ytp-flow-body"},
        h("h2",{className:"ytp-guide-heading"},button(h(React.Fragment,null,"风格指南",el("span","ytp-guide-collapse","收起")),close,{className:"ytp-guide-toggle","aria-label":"收起风格指南","aria-expanded":true})),
        el("p","ytp-style-prompt",text||"尚未填写风格提示词。"),
        actions(button("编辑风格指南",edit)),
        el("div","ytp-auto",
          h("label",{className:"ytp-auto-line"},h("strong",null,"自动优化"),
            h("input",{type:"checkbox",role:"switch",checked:!!guide.autoOptimize,disabled:busy,
              "aria-label":"自动优化","aria-describedby":"ytp-auto-help",
              onChange:e=>run("editGuide",{guide:{autoOptimize:e.target.checked}})})),
          h("p",{id:"ytp-auto-help",className:"ytp-muted"},"导出后抽样，次日起在空闲时核对记忆库。确认稿入库后，从多条一致改动中学习风格；也可从对话中学习长期偏好。")),
        (guide.learned||[]).some(r=>r.source==='记忆库确认稿')&&h('details',{className:'ytp-disclosure'},h('summary',null,'记忆库学习记录'),
          ...guide.learned.filter(r=>r.source==='记忆库确认稿').map(r=>h('div',{key:r.id,className:'ytp-style-change'},h('strong',null,r.text),
            ...r.evidence.map(e=>h('small',{key:e.id},e.library+' · '+e.source+'　'+e.before+' → '+e.after)),
            button('撤回这条偏好',()=>run('editGuide',{guide:{text:text.split('\n').filter(line=>line!==r.text).join('\n')},baseText:text}),{disabled:busy})))),
        (guide.learned||[]).some(r=>r.source==='用户对话')&&h('details',{className:'ytp-disclosure'},h('summary',null,'对话学习记录'),
          ...guide.learned.filter(r=>r.source==='用户对话').map(r=>h('div',{key:r.id,className:'ytp-style-change'},h('strong',null,r.text),h('small',null,'依据：'+r.quote),
            button('撤回这条偏好',()=>run('editGuide',{guide:{text:text.split('\n').filter(line=>line!==r.text).join('\n')},baseText:text}),{disabled:busy})))),
        guide.learned.some(r=>r.members?.length)&&h('details',{className:'ytp-disclosure'},h('summary',null,'已合并的风格偏好'),
          ...guide.learned.filter(r=>r.members?.length).map(r=>h('div',{key:r.id,className:'ytp-style-change'},
            h('strong',null,r.text),...r.members.map(m=>h('div',{key:m.id},h('small',null,m.source+' · '+m.text),
              m.quote&&p(m.quote),...(m.evidence||[]).map(e=>h('small',{key:e.id},e.library+' · '+e.source+'　'+e.before+' → '+e.after)))),
            button('恢复这组原始偏好',()=>run('expandStyleGroup',{id:r.id}),{disabled:busy})))),
        h(OptimizationDetails,{result:guide.lastOptimization,learned:guide.learned,libraries:doc.resources.tm}),
        doc.demo&&(!doc.state.historySeeded?actions(button("载入上次译文与确认稿",()=>run("seedHistory"),{disabled:busy})):
          el("small","ytp-muted","已载入上次译文与确认稿")))
    }
    function GuideEdit({ctx,sessionId,close}) {
      const {doc,error,busy,run}=useDocument(ctx,sessionId,false)
      const [draft,setDraft]=useState(null)
      const baseText=useRef(null)
      const text=doc?.effectiveStyle ?? doc?.state.guide.text ?? ""
      useEffect(()=>{if(doc&&draft===null){baseText.current=text;setDraft(text)}},[doc,draft,text])
      function save(){
        if(draft===text){close();return}
        run("editGuide",{guide:{text:draft},baseText:baseText.current},next=>{close();navigate(sessionId,"guide",next)})
      }
      return h("aside",{"data-guide-editor":"",className:"ytp-root ytp-editor"},h("style",null,css+extras+guideCss),
        el("div","ytp-dialog-header",h("h2",null,"编辑风格指南"),button("关闭",close,{className:"ytp-close"})),
        error&&h("p",{role:"alert",className:"ytp-error"},error),
        !doc||draft===null?p("正在读取指南…"):el("div","ytp-edit",
          field("翻译风格提示词",area("翻译风格提示词",draft,setDraft,7)),
          actions(primary("保存修改",save,busy),button("取消",close))))
    }

    function TranslationRow({r,compare}) {
      return h("article",{className:"ytp-translation"},
        el("div","ytp-rowmeta",h("strong",null,r.kind),el("small","ytp-muted","第 "+r.row+" 行 · "+r.language)),
        el("p","ytp-source",r.source),
        compare&&r.changed&&r.previousTarget&&el("p","ytp-before","上一版 · "+r.previousTarget),
        el("p","ytp-target",r.target),
        r.note&&el("p","ytp-attention",r.note),
        r.refs?.length>0&&h("details",{className:"ytp-evidence"},h("summary",null,"查看依据"),...r.refs.map((ref,i)=>h("p",{key:i},ref))))
    }
    function TrialView({doc,run,goto,busy}) {
      const s=doc.state
      return h(React.Fragment,null,subtitle("试译","先看代表条目，再决定是否把这套风格应用到全表。"),
        !s.samples.length?actions(primary("生成试译",()=>run("trial"),busy||!doc.mapped),
          !doc.mapped&&navButton("确认映射",()=>goto("file"))):
          h(React.Fragment,null,
            p("在聊天框输入“按钮更短，对白口语一点”，即可对照调整前后的译文。"),
            ...s.samples.map(r=>h(TranslationRow,{key:r.column+":"+r.row,r,compare:true})),
            actions(primary("翻译并生成报告",()=>run("translate",{},()=>goto("report")),busy),button("重新试译",()=>run("trial"),{disabled:busy}))))
    }
    function ReportView({doc,run,busy,goto}) {
      const [filter,setFilter]=useState("all")
      const receipt=doc.receipt
      if(!receipt)return h(React.Fragment,null,subtitle("翻译报告","完成试译后可生成译文文件与逐行报告。"),navButton("查看试译",()=>goto("trial")))
      const report=receipt.report
      const list=receipt.results.filter(r=>filter==="all"||!!r.note)
      return h(React.Fragment,null,subtitle("翻译报告",doc.workbook.fileName+" · "+doc.workbook.sheet),
        el("div","ytp-metrics",...[["本次译出",report.translated],["保留已有",report.preserved],["需确认",report.attention]].map(([name,num])=>
          h("div",{key:name},el("small","ytp-muted",name),el("strong",name==="需确认"&&num?"ytp-caution":"",String(num))))),
        !doc.state.report&&p("当前展示的是上一次导出的结果。调整试译后可重新生成报告。"),
        actions(primary("打开译文 Excel",()=>run("openOutput"),busy)),
        p("已写入项目文件夹 · "+receipt.path),
        el("div","ytp-split",h("h3",null,"逐条译文"),h("select",{"aria-label":"筛选报告",value:filter,onChange:e=>setFilter(e.target.value)},option("all","全部条目"),option("attention","仅看需确认"))),
        ...list.map(r=>h("div",{key:r.column+":"+r.row},r.status==="preserved"&&el("small","ytp-kept","保留已有译文"),h(TranslationRow,{r}))),
        list.length===0&&p("没有需要确认的条目。"))
    }
    function useDocument(ctx,sessionId,poll,enabled=true) {
      const [doc,setDoc]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState("")
      const alive=useRef(false),working=useRef(false),revision=useRef(-1)
      function accept(record) {
        if(!alive.current||record.unchanged||record.revision<revision.current)return
        revision.current=record.revision
        setDoc(record)
      }
      useEffect(()=>{
        let active=true,timer
        if(!enabled)return
        alive.current=true;revision.current=-1
        async function refresh() {
          try {const result=await api(ctx,sessionId,"status",{since:revision.current});if(active)accept(result)}
          catch(err){if(active)setError(err.message)}
          if(active&&poll)timer=setTimeout(refresh,1200)
        }
        refresh()
        return ()=>{active=false;alive.current=false;clearTimeout(timer)}
      },[ctx,sessionId,poll,enabled])
      async function run(op,args={},success) {
        if(working.current)return
        working.current=true;setBusy(true);setError("")
        try {const record=await api(ctx,sessionId,op,args);if(alive.current){accept(record);success?.(record)}}
        catch(err){if(alive.current)setError(err.message)}
        finally {working.current=false;if(alive.current)setBusy(false)}
      }
      return {doc,busy,error,run,accept}
    }
    function Dialog({title,onClose,children,libraryPicker=false,committing=false}) {
      const ref=useRef()
      React.useLayoutEffect(()=>{
        const dialog=ref.current
        if(!dialog.open)dialog.showModal()
        return ()=>{if(dialog.open)dialog.close()}
      },[])
      return h("dialog",{ref,className:libraryPicker?"ytp-dialog ytp-library-dialog":"ytp-dialog","aria-label":title,onCancel:e=>{e.preventDefault();if(!committing)onClose()},
        onClick:e=>{if(committing||e.target!==ref.current)return;const b=ref.current.getBoundingClientRect();if(e.clientX<b.left||e.clientX>b.right||e.clientY<b.top||e.clientY>b.bottom)onClose()}},
        el("div","ytp-dialog-header",h("h2",null,title),button("关闭",onClose,{className:"ytp-close","aria-label":"关闭"+title,disabled:committing})),
        el("div","ytp-dialog-body",children))
    }
    function Workflow({ctx,sessionId}) {
      const view=useWorkflowView(sessionId)
      const [dialog,setDialog]=useState(""),[map,setMap]=useState(null)
      const shown=view!=="home"||Boolean(dialog)
      const {doc,busy,run,error,accept}=useDocument(ctx,sessionId,shown,shown)
      const body=useRef(null)
      function goto(next) {
        if(next==="file"&&!doc?.demo)return
        if(["file","tb","tm"].includes(next)){setMap(null);setDialog(next);return}
        setDialog("");showWorkflowView(sessionId,next)
      }
      useEffect(()=>{
        function open(e){
          if(e.detail.sessionId!==sessionId)return
          if(e.detail.doc)accept(e.detail.doc)
          goto(e.detail.view)
        }
        window.addEventListener(openEvent,open)
        return ()=>{window.removeEventListener(openEvent,open);showWorkflowView(sessionId,"home")}
      },[sessionId])
      useEffect(()=>{
        if(view==="home")return
        const id=requestAnimationFrame(()=>body.current?.closest("[data-translation-flow]")?.scrollIntoView({block:"start"}))
        return ()=>cancelAnimationFrame(id)
      },[view])
      if(!shown)return null
      if(!doc)return el("div","ytp-note",error||"正在读取翻译项目…")
      const activeGuide=view==="guide"
      const edit=()=>editInSidebar(sessionId)
      const errorView=error&&h("p",{className:"ytp-error",role:"alert"},error)
      return h("div",{className:"ytp-root","data-translation-flow":view},
        h("style",null,css+extras+guideCss),
        !dialog&&errorView,
        view!=="home"&&el("section","ytp-card",
            !activeGuide&&el("div","ytp-cardhead",el("small","ytp-kicker",doc.workbook.fileName),
              button("收起",()=>goto("home"),{className:"ytp-close","aria-label":"收起当前内容"})),
            h("div",{className:"ytp-inline",ref:body},
              activeGuide?h(GuideRead,{sessionId,doc,run,busy,edit,close:()=>{goto("home");document.getElementById("ytp-guide-trigger-"+sessionId)?.focus({preventScroll:true})}}):
                view==="trial"?el("div","ytp-flow-body",h(TrialView,{doc,busy,run,goto})):el("div","ytp-flow-body",h(ReportView,{doc,busy,run,goto}))),
            null),
        dialog&&(dialog!=="file"||doc.demo)&&h(Dialog,{key:dialog,title:{file:"文件与列映射",tb:"选择术语库",tm:"选择记忆库"}[dialog],onClose:()=>setDialog(""),
            libraryPicker:dialog!=="file",committing:dialog!=="file"&&busy},
          dialog==="file"?h(React.Fragment,null,errorView,h(FileView,{doc,busy,run,goto,draft:map,setDraft:setMap})):
            h(ResourceView,{ctx,sessionId,doc,kind:dialog,run,busy,errorView,close:()=>setDialog("")})))
    }
    function apply(ctx) {
      ctx.slots.inject("conversation.input.left",()=>ctx.slots.register({
        name:"conversation.input.left",id:"yeehe-translation-preview-actions",inject:()=>({ctx})
      },props=>h(Shortcut,{...props,key:props.sessionId})))
      ctx.effect(()=>ctx.slots.registerFactory({name:"yeehe.translation-preview.activity",scope:"session"},
        props=>h(Workflow,{ctx,sessionId:props.sessionId,key:props.sessionId})),"翻译项目对话内容")
      ctx.effect(()=>ctx.slots.registerFactory({name:"yeehe.translation-preview.guide-editor",scope:"session"},
        props=>h(GuideEdit,{ctx,...props,key:props.sessionId})),"项目风格指南编辑")
    }
    return {inject:["slots","connection"],apply}
  }
})
