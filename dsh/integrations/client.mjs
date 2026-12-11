window.__ModuleLoader__.load({
  id: "@yeehe/dsh-integrations",
  factory(require) {
    const React = require("react")
    const {createElement:h, useState, useEffect, useRef} = React
    const css = `
      .yx {font:inherit;color:inherit;min-width:0;--edge:color-mix(in srgb,currentColor 19%,transparent)}
      .yx form,.yx section,.yx .yx-stack {display:grid;gap:12px;min-width:0}
      .yx section + section {border-top:1px solid var(--edge);padding-top:20px;margin-top:22px}
      .yx h3 {font-size:16px;margin:0;font-weight:620}.yx p {margin:0}
      .yx label {display:grid;gap:6px;font-size:13px;min-width:0}.yx input,.yx textarea,.yx select,.yx button {
        box-sizing:border-box;font:inherit;color:inherit;background:transparent;border:1px solid var(--edge);border-radius:7px;padding:7px 10px}
      .yx :is(input,textarea,select):not([type=checkbox]) {width:100%}.yx input[type=checkbox]{accent-color:currentColor}
      .yx label.yx-check,.yx .yx-line {display:flex;align-items:center;gap:8px;flex-wrap:wrap}
      .yx .yx-cols {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr));gap:12px}
      .yx button {cursor:pointer}.yx button:disabled {opacity:.45;cursor:default}
      .yx .yx-main {background:var(--dsw-alias-label-primary,CanvasText);color:var(--dsw-alias-bg-base,Canvas);font-weight:600}
      .yx :is(input,button,textarea,select):focus-visible {outline:2px solid var(--dsw-alias-label-primary,Highlight);outline-offset:2px}
      .yx select option {background:Canvas;color:CanvasText}.yx small {font-size:12px;color:var(--dsw-alias-label-secondary,inherit)}
      .yx [role=alert] {color:var(--dsw-alias-label-danger,inherit);border-inline-start:2px solid currentColor;padding-inline-start:8px}
      .yx .yx-scroll {max-height:390px;overflow:auto}.yx table{font-size:13px;border-collapse:collapse;width:100%;text-align:left}
      .yx td,.yx th{padding:7px 9px;vertical-align:top;border-bottom:1px solid var(--edge);overflow-wrap:anywhere}
      .yx .yx-drop{border:1px dashed var(--edge);border-radius:10px;text-align:center;padding:26px 12px}
      .yx .yx-file{padding:8px 0;border-bottom:1px solid var(--edge)}.yx progress{width:100%;height:8px}
      .yx .yx-muted{font-size:13px;color:var(--dsw-alias-label-secondary,inherit)}
    `
    function button(label,fn,disabled=false,primary=false) {
      return h("button",{type:"button",onClick:fn,disabled,className:primary?"yx-main":undefined},label)
    }
    const line=(...children)=>h("div",{className:"yx-line"},...children)
    const cols=(...children)=>h("div",{className:"yx-cols"},...children)
    const field=(label,control)=>h("label",null,label,control)
    const edit=(label,value,update,props={})=>field(label,h("input",{value,onChange:e=>update(e.target.value),...props}))
    const check=(label,value,update,disabled=false)=>h("label",{className:"yx-check"},h("input",{type:"checkbox",checked:value,disabled,onChange:e=>update(e.target.checked)}),label)
    const select=(label,value,update,options)=>field(label,h("select",{"aria-label":label,value,onChange:e=>update(e.target.value)},
      ...options.map(([key,title])=>h("option",{key,value:key},title))))
    function useAction() {
      const [error,setError]=useState(""),[busy,setBusy]=useState(false)
      const lock=useRef(false)
      async function run(fn) {
        if(lock.current)return
        lock.current=true;setBusy(true);setError("")
        try {return await fn()} catch(e){setError(e.message || "操作失败")}
        finally {lock.current=false;setBusy(false)}
      }
      return {run,busy,error}
    }
    function frame(action,...content){
      return h("div",{className:"yx"},h("style",null,css),...content,action.busy&&h("p",{role:"status"},"正在处理…"),
        action.error&&h("p",{role:"alert"},action.error))
    }
    function grid(headings,rows){
      return h("div",{className:"yx-scroll"},h("table",null,h("thead",null,h("tr",null,...headings.map(t=>h("th",{key:t},t)))),
        h("tbody",null,...rows.map((cells,i)=>h("tr",{key:i},...cells.map((c,j)=>h("td",{key:j},c)))))))
    }
    const excelStyle = `
      .yx-excel{width:100%;max-width:1160px;margin:0 auto;padding:clamp(16px,3vw,38px);box-sizing:border-box;overflow-wrap:anywhere}
      .yx-excel h1{font-size:24px;line-height:1.3;letter-spacing:-.025em;margin:0 0 24px;font-weight:650}
      .yx-excel section{gap:10px}.yx-excel .yx-line{align-items:end}.yx-excel .yx-path{display:grid;gap:5px}
      .yx-excel .yx-line .yx-flex{flex:1 1 190px;min-width:0}.yx-excel .yx-actions{align-items:center}
      .yx-excel :is(button,input,select){min-height:34px}.yx-excel input[type=checkbox]{min-height:auto}
      .yx-excel .yx-check{display:inline-flex;align-items:center;padding:4px 5px 4px 0}
      .yx-excel .yx-number{width:85px}.yx-excel .yx-output{display:grid;gap:7px;font-size:13px}
      .yx-excel .yx-scroll{max-height:460px;border:1px solid var(--edge);border-radius:7px}
      .yx-excel th{font-weight:550;white-space:nowrap}.yx-excel .yx-value{min-height:unset;white-space:pre-wrap;text-align:left}
      .yx-excel .yx-value{width:100%;border:0;padding:3px 2px;text-decoration:underline;text-underline-offset:3px}
      .yx-excel .yx-value{font-weight:400;color:inherit;text-decoration:none}.yx-excel .yx-value:hover{text-decoration:underline}
      .yx-excel strong[data-change=removed]{color:color-mix(in srgb,var(--dsw-alias-label-danger,light-dark(#cf344c,#f7a29d)) 75%,var(--dsw-alias-label-primary,CanvasText));font-weight:700}
      .yx-excel strong[data-change=added]{color:color-mix(in srgb,var(--dsw-alias-label-success,light-dark(#248258,#9bd9b5)) 75%,var(--dsw-alias-label-primary,CanvasText));font-weight:700}
      .yx-excel .yx-filename{display:block;font-weight:500}.yx-excel .yx-filename + small{display:block}
      .yx-excel dialog{background:var(--dsw-alias-bg-base,Canvas);color:var(--dsw-alias-label-primary,CanvasText);border:1px solid var(--edge);
        box-sizing:border-box;border-radius:12px;width:min(420px,calc(100% - 28px));max-height:85vh;padding:22px;margin:auto}
      .yx-excel dialog::backdrop{background:rgb(0 0 0 / .4)}.yx-excel dialog h3{margin:0 0 12px}
      .yx-excel dialog:has(.yx-paired){width:min(560px,calc(100% - 28px))}
      .yx-excel .yx-paired h4{margin:8px 0 0;font-size:14px;font-weight:600}
      .yx-excel .yx-paired .yx-cols,.yx-excel .yx-pair-row{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 16px}
      .yx-excel .yx-pair-row button{justify-self:start}.yx-excel .yx-paired>.yx-line:last-child{justify-content:flex-end}
      .yx-excel fieldset{border:0;margin:0;padding:0;min-width:0}.yx-excel legend{margin-block-end:5px;font-size:13px}
      .yx-excel button.yx-swatch{display:inline-block;width:23px;height:23px;min-height:23px;padding:0;background:var(--swatch)}
      .yx-excel .yx-swatch[aria-pressed=true]{outline:2px solid currentColor;outline-offset:2px}
      .yx-excel :is(button,input,select):not(:disabled):hover{border-color:color-mix(in srgb,currentColor 45%,transparent)}
    `
    function desktopCall(props,module) {
      return props.call || ((op,args={})=>props.rpc(module,{op,...args}))
    }
    async function pickExcelPath(kind) {
      const picker=window.__DSH_DIRECTORY_PICKER__
      const select=kind==="folder"?picker?.pick:picker?.pickWorkbook
      if(!select)throw Error("无法打开桌面选择器，请粘贴完整路径。")
      return (await select()) || ""
    }
    function excelPage(title,action,...children) {
      return h("div",{className:"yx yx-excel"},h("style",null,css+excelStyle),h("h1",null,title),
        ...children,action.busy&&h("p",{className:"yx-muted",role:"status"},"正在处理…"),
        action.error&&h("p",{role:"alert"},action.error))
    }
    function NativePath({label,value,onChange,pick,folderOnly,busy,placeholder,tail}) {
      const id=React.useId()
      return h("div",{className:"yx-path"},h("label",{htmlFor:id},label),h("div",{className:"yx-line"},
        h("input",{id,value,placeholder,className:"yx-flex",disabled:busy,onChange:e=>onChange(e.target.value)}),
        ...((folderOnly?["folder"]:["file","folder"]).map(kind=>h("button",{type:"button",key:kind,disabled:busy,
          onClick:()=>pick(kind)},kind==="file"?"选择文件":"选择文件夹"))),tail))
    }
    function Modal({title,close,children}) {
      const ref=useRef(null),id=React.useId()
      useEffect(()=>{const dialog=ref.current;dialog.showModal();return()=>dialog.close()},[])
      return h("dialog",{ref,"aria-labelledby":id,onCancel:e=>{e.preventDefault();close()}},h("h3",{id},title),children)
    }
    function ResultsFile({result,call,act}) {
      if(!result?.outputFile)return null
      const path=result.outputFile
      return h("div",{className:"yx-output"},h("span",null,path),line(
        button("打开文件",()=>act.run(()=>call("open",{path})),act.busy),
        button("打开输出目录",()=>act.run(()=>call("openFolder",{path})),act.busy)))
    }
    const blankMatch=()=>({reference:"",fields:[],unmatched:false,referenceB:"",fieldsB:{}})
    function FieldSettings({headers,settings,save,close}) {
      const common=headers.common_headers,allowed=common.filter(f=>f!==settings.reference)
      const left=headers.headers_a,right=headers.headers_b
      const [paired,setPaired]=useState(common.length<2||!!settings.referenceB)
      const [ref,setRef]=useState(left.includes(settings.reference)?settings.reference:"")
      const [refB,setRefB]=useState(settings.referenceB||settings.reference||"")
      const [fields,setFields]=useState(settings.fields.filter(f=>allowed.includes(f)))
      const [pairs,setPairs]=useState(()=>settings.fields.length?settings.fields.map(a=>[a,settings.fieldsB?.[a]||a]):[["",""]])
      const [unmatched,setUnmatched]=useState(settings.unmatched)
      const options=(values,omit="")=>[["","选择表头"],...values.filter(f=>f!==omit).map(f=>[f,f])]
      if(paired){
        const valid=ref&&refB&&pairs.every(([a,b])=>a&&b&&a!==ref&&b!==refB)&&
          [0,1].every(index=>new Set(pairs.map(p=>p[index])).size===pairs.length)
        const update=(i,which,value)=>setPairs(pairs.map((p,j)=>i!==j?p:which===0?[value,right.includes(value)?value:p[1]]:[p[0],value]))
        return h(Modal,{title:"设置字段匹配",close},h("div",{className:"yx-stack yx-paired"},
          h("small",null,common.length<2?"共同表头不足。请分别选择两侧含义相同的列。":"选择两侧对应的列。"),
          h("h4",null,"按哪一列匹配行？"),cols(select("A 参考字段",ref,v=>{setRef(v);if(right.includes(v))setRefB(v)},options(left)),
            select("B 参考字段",refB,setRefB,options(right))),
          h("h4",null,"比较哪些列的内容？"),...pairs.map(([a,b],i)=>h("div",{className:"yx-pair-row",key:i},
            select("A 比对字段 "+(i+1),a,v=>update(i,0,v),options(left,ref)),
            select("B 比对字段 "+(i+1),b,v=>update(i,1,v),options(right,refB)),
            pairs.length>1&&button("移除",()=>setPairs(pairs.filter((_,j)=>j!==i))))),
          line(button("添加字段",()=>setPairs([...pairs,["",""]]),pairs.length>=Math.min(left.length,right.length)-1)),
          check("标记未匹配行",unmatched,setUnmatched),line(button("取消",close),button("确定",()=>save({
            reference:ref,referenceB:refB,fields:pairs.map(([a])=>a),fieldsB:Object.fromEntries(pairs),unmatched}),!valid,true))))
      }
      return h(Modal,{title:"设置字段匹配",close},h("div",{className:"yx-stack"},
        h("small",null,"文件 A 表头 "+headers.headers_a.length+" · 文件 B 表头 "+headers.headers_b.length+" · 共同表头 "+common.length),
        select("参考字段",ref,key=>{setRef(key);setFields(old=>old.filter(f=>f!==key))},
          [["","选择用于匹配两侧数据行的字段"],...common.map(f=>[f,f])]),
        h("fieldset",null,h("legend",null,"比对字段"),line(...common.map(f=>h("label",{className:"yx-check",key:f},
          h("input",{type:"checkbox",checked:fields.includes(f),disabled:ref===f,onChange:e=>setFields(e.target.checked?[...fields,f]:fields.filter(v=>v!==f))}),f)))),
        button("分别选择 A、B 字段",()=>{setRefB(ref);setPairs(fields.length?fields.map(f=>[f,f]):[["",""]]);setPaired(true)}),
        check("标记未匹配行",unmatched,setUnmatched),line(button("取消",close),button("确定",()=>save({reference:ref,fields,unmatched}),!ref||!fields.length,true))))
    }
    const palette=[["红色","#f44336"],["橙色","#ff9800"],["黄色","#ffeb3b"],["绿色","#4caf50"],["蓝色","#2196f3"],["紫色","#9c27b0"]]
    function MarkSettings({confirm,close,busy}) {
      const [side,setSide]=useState("A"),[color,setColor]=useState("#ffd966")
      return h(Modal,{title:"批量标记原表",close},h("div",{className:"yx-stack"},
        select("标记到",side,setSide,[["A","文件 A"],["B","文件 B"]]),edit("标记颜色",color,setColor,{type:"color"}),
        line(...palette.map(([name,value])=>h("button",{key:value,type:"button",className:"yx-swatch","aria-label":name,title:name,
          "aria-pressed":value===color,style:{"--swatch":value},onClick:()=>setColor(value)}))),
        h("small",null,"标记会写入所选一侧的原文件。"),line(button("取消",close,busy),button("确认标记",()=>confirm(side,color),busy,true))))
    }
    // Outside short changed ranges, compute LCS split scores with a bit per column.
    // This keeps the alignment exact without allocating a quadratic matrix for long cells.
    function prefixScores(left,right) {
      const masks=new Map()
      right.forEach((ch,i)=>masks.set(ch,(masks.get(ch)||0n)|(1n<<BigInt(i))))
      let row=0n
      for(const ch of left){
        const match=masks.get(ch)
        if(match){const x=row|match;row=x&~(x-((row<<1n)|1n))}
      }
      const bits=row.toString(2),scores=new Uint32Array(right.length+1)
      for(let i=0;i<right.length;i++)scores[i+1]=scores[i]+(bits[bits.length-1-i]==="1"?1:0)
      return scores
    }
    function changedSegments(leftText,rightText) {
      const left=Array.from(String(leftText??"")),right=Array.from(String(rightText??""))
      const leftRuns=[],rightRuns=[]
      function append(runs,changed,text) {
        if(!text)return
        const last=runs[runs.length-1]
        if(last&&last.changed===changed)last.text+=text
        else runs.push({text,changed})
      }
      function common(text){append(leftRuns,false,text);append(rightRuns,false,text)}
      function align(a,b) {
        let head=0,tail=0
        while(head<Math.min(a.length,b.length)&&a[head]===b[head])head++
        common(a.slice(0,head).join(""))
        while(tail<Math.min(a.length,b.length)-head&&a[a.length-1-tail]===b[b.length-1-tail])tail++
        const suffix=tail?a.slice(-tail).join(""):""
        a=a.slice(head,a.length-tail);b=b.slice(head,b.length-tail)
        if(!a.length||!b.length){append(leftRuns,true,a.join(""));append(rightRuns,true,b.join(""))}
        else if(a.length===1||b.length===1){
          const shortLeft=a.length===1,long=shortLeft?b:a,letter=shortLeft?a[0]:b[0],index=long.indexOf(letter)
          if(index<0){append(leftRuns,true,a.join(""));append(rightRuns,true,b.join(""))}
          else{
            const changed=shortLeft?rightRuns:leftRuns
            append(changed,true,long.slice(0,index).join(""));common(letter);append(changed,true,long.slice(index+1).join(""))
          }
        }
        else if(a.length*b.length<=100000){
          const cols=b.length+1,table=new Uint32Array((a.length+1)*cols)
          for(let i=a.length-1;i>=0;i--){
            for(let j=b.length-1;j>=0;j--){
              const k=i*cols+j
              table[k]=a[i]===b[j]?1+table[k+cols+1]:Math.max(table[k+cols],table[k+1])
            }
          }
          let i=0,j=0
          while(i<a.length&&j<b.length){
            const k=i*cols+j
            if(a[i]===b[j]){common(a[i]);i++;j++}
            else if(table[k+cols]>=table[k+1])append(leftRuns,true,a[i++])
            else append(rightRuns,true,b[j++])
          }
          append(leftRuns,true,a.slice(i).join(""));append(rightRuns,true,b.slice(j).join(""))
        }else{
          const middle=Math.floor(a.length/2),first=a.slice(0,middle),second=a.slice(middle)
          const front=prefixScores(first,b),back=prefixScores([...second].reverse(),[...b].reverse())
          let split=0,best=0
          for(let j=0;j<=b.length;j++){const n=front[j]+back[b.length-j];if(n>best){best=n;split=j}}
          if(best){align(first,b.slice(0,split));align(second,b.slice(split))}
          else{append(leftRuns,true,a.join(""));append(rightRuns,true,b.join(""))}
        }
        common(suffix)
      }
      align(left,right)
      return {a:leftRuns,b:rightRuns}
    }
    function PreviewValues({row,open,busy}) {
      const unmatched=row.diff_kind==="unmatched_reference"
      const structural=row.diff_kind==="sheet"
      const runs=React.useMemo(()=>unmatched||structural?null:changedSegments(row.value_a,row.value_b),[unmatched,structural,row.value_a,row.value_b])
      return ["a","b"].map(side=>{
        const path=row["file_path_"+side],sheet=row["sheet_"+side]??row.sheet,cell=structural&&sheet?"A1":row["cell_address_"+side]??row.cell_address
        if(!path||!cell)return h("td",{key:side},h("small",null,"—"))
        const change=side==="a"?"removed":"added",label=side.toUpperCase()
        const values=structural?[h("strong",{key:"name","data-change":change},sheet)]:
          unmatched?[h("small",{key:"side"},"仅 "+label+" 有 · "),h("strong",{key:"v","data-change":change},row.reference_value)]:
          runs[side].map((r,i)=>r.changed?h("strong",{key:i,"data-change":change},r.text):r.text)
        return h("td",{key:side},h("button",{type:"button",className:"yx-value",disabled:busy,
          title:"打开文件 "+label+" · "+sheet+"!"+cell,onClick:()=>open({path,sheet,cell})},values.length?values:h("small",null,"（空）")))
      })
    }
    const previewSize=50
    const diffDraftKey="yeehe.excel.diff.v2"
    function readDiffDraft(enabled) {
      if(!enabled)return null
      try{return JSON.parse(window.localStorage.getItem(diffDraftKey))}catch{return null}
    }
    function Diff(props) {
      const call=desktopCall(props,"diff"),act=useAction()
      const direct=!!props.call&&!props.taskId
      const [draft]=useState(()=>readDiffDraft(direct))
      const [restoring,setRestoring]=useState(true)
      const [left,setLeft]=useState(draft?.left||""),[right,setRight]=useState(draft?.right||""),[mode,setMode]=useState(draft?.mode||"position")
      const [settings,setSettings]=useState(()=>draft?.settings||blankMatch()),[headers,setHeaders]=useState(null),[mark,setMark]=useState(false)
      const [ignoreCase,setCase]=useState(!!draft?.ignoreCase),[trim,setTrim]=useState(!!draft?.trim)
      const [result,setResult]=useState(null),[page,setPage]=useState(null),[query,setQuery]=useState(""),[filter,setFilter]=useState("")
      const [out,setOut]=useState(null),[notice,setNotice]=useState("")
      const changes=useRef(0)
      const pageOf=(id,offset,q)=>call("page",{resultId:id,offset,query:q,limit:previewSize})
      function clearResult(){changes.current++;setResult(null);setPage(null);setQuery("");setFilter("");setOut(null);setNotice("");setMark(false)}
      useEffect(()=>{
        let alive=true
        const version=changes.current
        const valid=()=>alive&&version===changes.current
        setRestoring(true)
        const id=props.taskId||draft?.resultId
        const lookup=direct&&draft&&!id?Promise.resolve({}):call("status",id?{resultId:id}:{})
        lookup.then(async restored=>{
          if(!valid()||!restored.resultId)return
          const q=draft?.filter||""
          if(!draft){
            setLeft(restored.left);setRight(restored.right);setMode(restored.mode);setSettings({reference:restored.reference||"",fields:restored.fields||[],unmatched:!!restored.unmatched,referenceB:restored.referenceB||"",fieldsB:restored.fieldsB||{}})
            setCase(!!restored.ignoreCase);setTrim(!!restored.trim)
          }
          if(restored.requiresRecompare){setNotice("已恢复上次的路径。旧版比对结果需要重新计算。");return}
          const previous=await pageOf(restored.resultId,draft?.offset||0,q)
          if(!valid())return
          setQuery(q);setFilter(q);setResult(restored);setPage(previous)
        }).catch(e=>{if(valid())setNotice(e.message)}).finally(()=>{if(alive)setRestoring(false)})
        return()=>{alive=false}
      },[props.taskId,props.sessionId])
      useEffect(()=>{
        if(restoring||!direct)return
        try{window.localStorage.setItem(diffDraftKey,JSON.stringify({left,right,mode,settings,ignoreCase,trim,
          resultId:result?.resultId||"",filter,offset:page?.offset||0}))}catch{}
      },[restoring,direct,left,right,mode,settings,ignoreCase,trim,result,filter,page])
      function changePath(set,value){set(value);setSettings(blankMatch());clearResult()}
      async function pick(kind,set){const path=await pickExcelPath(kind);if(path)changePath(set,path)}
      function openSettings(){return act.run(async()=>setHeaders(await call("headers",{left:left.trim(),right:right.trim()})))}
      async function compare(){
        clearResult()
        const data=await call("compare",{left:left.trim(),right:right.trim(),mode,...(mode==="field_match"?settings:{ignoreCase,trim})})
        const firstPage=await pageOf(data.resultId,0,"")
        setPage(firstPage);setResult(data)
      }
      const open=value=>act.run(()=>call("open",value)),hasPaths=left.trim()&&right.trim(),meta=result?.meta||{}
      const entries=page?.records||[],matches=page?.matched_count||0
      if(restoring)return excelPage("Diff 对比",act,h("p",{role:"status"},"正在恢复上次比对…"))
      return excelPage("Diff 对比",act,h("section",null,
        ...[["A",left,setLeft,"旧文件或旧版目录"],["B",right,setRight,"新文件或新版目录"]].map(([side,value,set,placeholder])=>
          h(NativePath,{key:side,label:"路径 "+side,value,onChange:v=>changePath(set,v),pick:kind=>act.run(()=>pick(kind,set)),placeholder,busy:act.busy})),
        line(field("比对方式",h("select",{"aria-label":"比对方式",value:mode,disabled:act.busy,onChange:e=>{const v=e.target.value;setMode(v);clearResult();if(v==="field_match"&&hasPaths)void openSettings()}},
          h("option",{value:"position"},"按位置比对"),h("option",{value:"field_match"},"按字段匹配"))),
          mode==="field_match"&&button("设置字段匹配",openSettings,act.busy||!hasPaths),
          button("开始比对",()=>act.run(compare),act.busy||!hasPaths||(mode==="field_match"&&!settings.fields.length),true),
          button("清空结果",()=>act.run(async()=>{if(props.call)await call("clear",{resultId:result.resultId});clearResult()}),act.busy||!result)),
        mode==="position"?h("details",null,h("summary",null,"比对选项"),h("p",{className:"yx-muted"},"同名工作表优先匹配，其余按标签顺序配对。逐格比较内容和公式。"),line(check("忽略大小写",ignoreCase,v=>{setCase(v);clearResult()},act.busy),
          check("忽略首尾空格",trim,v=>{setTrim(v);clearResult()},act.busy))):
          settings.reference&&h("small",null,"参考字段 "+settings.reference+" · 比对字段 "+settings.fields.join("、")),
        headers&&h(FieldSettings,{headers,settings,close:()=>setHeaders(null),save:v=>{setSettings(v);setHeaders(null);clearResult()}}),
        !result&&notice&&h("p",{role:"alert"},notice)),
        result&&h("section",null,h("h3",null,"差异预览 · "+result.total+" 处"),
          h("small",null,[meta.mode_label,"A 文件 "+(meta.files_in_a||0),"B 文件 "+(meta.files_in_b||0),"配对 "+(meta.matched_pairs||0)].filter(Boolean).join(" · ")),
          (meta.files_in_a>meta.matched_pairs||meta.files_in_b>meta.matched_pairs)&&h("p",{className:"yx-muted"},"仅比较配对文件。未配对 A "+(meta.files_in_a-meta.matched_pairs)+" 个、B "+(meta.files_in_b-meta.matched_pairs)+" 个。"),
          result.mode==="field_match"&&h("p",{className:"yx-muted"},"匹配 "+(meta.paired_reference_rows||0)+" 对行，未匹配 "+(meta.unmatched_reference_rows||0)+" 行，已比较 "+(meta.compared_field_count||0)+" 个字段值。"),
          h("form",{onSubmit:e=>{e.preventDefault();act.run(async()=>{const q=query.trim();setPage(await pageOf(result.resultId,0,q));setFilter(q)})}},
            line(h("label",{className:"yx-flex"},"筛选差异",h("input",{value:query,disabled:act.busy,onChange:e=>setQuery(e.target.value)})),
              h("button",{type:"submit",disabled:act.busy},"筛选"))),
          entries.length?h("div",{className:"yx-scroll"},h("table",null,h("thead",null,h("tr",null,
            ...["文件 / 工作表","位置","A · 原值","B · 新值"].map(t=>h("th",{key:t},t)))),h("tbody",null,...entries.map((row,i)=>{
              const place=row.diff_kind==="sheet"?"工作表":result.mode==="field_match"?[row.reference_field,row.reference_value,row.compare_field].filter(Boolean).join(" · "):row.cell_address
              return h("tr",{key:i},h("td",null,h("span",{className:"yx-filename"},row.filename_a===row.filename_b?row.filename_a:[row.filename_a,row.filename_b].join(" / ")),
                h("small",null,row.sheet_a===row.sheet_b?row.sheet:"A · "+(row.sheet_a||"—")+" / B · "+(row.sheet_b||"—"))),h("td",null,place),h(PreviewValues,{row,open,busy:act.busy}))
            })))):h("p",{className:"yx-muted"},result.total?"没有符合筛选条件的差异。":result.mode==="field_match"&&!meta.compared_field_count?"没有可比对的字段值。请核对参考字段，或勾选「标记未匹配行」。":"已比对的内容一致。"),
          matches>0&&line(button("上一页",()=>act.run(async()=>setPage(await pageOf(result.resultId,Math.max(0,page.offset-previewSize),filter))),act.busy||!page.offset),
            h("small",null,"显示 "+(page.offset+1)+"–"+(page.offset+entries.length)+" / "+matches),
            button("下一页",()=>act.run(async()=>setPage(await pageOf(result.resultId,page.offset+previewSize,filter))),act.busy||!page.preview_truncated)),
          line(button("导出结果",()=>act.run(async()=>setOut(await call("export",{resultId:result.resultId,query:filter}))),act.busy||!matches),
            button("批量标记原表",()=>setMark(true),act.busy||!matches)),
          mark&&h(MarkSettings,{busy:act.busy,close:()=>{if(!act.busy)setMark(false)},confirm:(side,color)=>act.run(async()=>{
            setMark(false);const v=await call("highlight",{resultId:result.resultId,side,color,query:filter});setNotice("已标记 "+v.changed+" 处，涉及 "+v.books+" 个工作簿。")
          })}),notice&&h("p",{role:"status"},notice),h(ResultsFile,{result:out,call,act})))
    }
    async function copyCell(value) {
      const text=String(value??"")
      try{await navigator.clipboard.writeText(text);return}catch{}
      const area=document.createElement("textarea")
      area.value=text;area.style.cssText="position:fixed;left:-9999px;top:0";document.body.append(area)
      const original=document.activeElement
      try{
        area.select()
        if(!document.execCommand("copy"))throw Error("无法复制单元格内容，请检查剪贴板权限。")
      }finally{area.remove();original?.focus()}
    }
    const crossStyle = `
      .yx-cross{container-type:inline-size;height:100%;min-height:0;min-width:0}
      .yx-cross .cross-layout{height:100%;display:grid;grid-template-columns:minmax(0,1fr);overflow:hidden}
      .yx-cross .cross-layout[data-panel=true]{grid-template-columns:minmax(310px,.82fr) minmax(365px,1.18fr)}
      .yx-cross .cross-main{min-width:0;overflow:auto;padding:clamp(20px,3cqw,38px);max-width:980px;box-sizing:border-box;width:100%;margin-inline:auto}
      .yx-cross .cross-main h1{font-size:24px;letter-spacing:-.025em;margin:0 0 26px}
      .yx-cross .yx-path{display:grid;gap:6px}.yx-cross .yx-path .yx-flex{flex:1 1 190px}
      .yx-cross [data-panel=true] .yx-path .yx-line{display:grid;grid-template-columns:auto auto 1fr}
      .yx-cross [data-panel=true] .yx-path input{grid-column:1 / -1}
      .yx-cross .cross-form{display:grid;grid-template-columns:minmax(90px,1fr) 86px;align-items:end;gap:12px}
      .yx-cross .cross-panel{border-inline-start:1px solid var(--edge);min-width:0;min-height:0;display:flex;flex-direction:column;overflow:hidden}
      .yx-cross .cross-head,.yx-cross .cross-foot{padding:16px 20px;flex:none}
      .yx-cross .cross-head{border-bottom:1px solid var(--edge);display:flex;align-items:flex-start;justify-content:space-between;gap:10px}
      .yx-cross .cross-head h2{font-size:18px;margin:0 0 5px;font-weight:630}
      .yx-cross .cross-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;border-top:1px solid var(--edge)}
      .yx-cross .cross-scroll{flex:1 1 auto;overflow:auto;min-height:0;overscroll-behavior:contain;padding:0 20px}
      .yx-cross .cross-toolbar{padding:14px 20px 6px;display:grid;gap:8px}
      .yx-cross .cross-filter-actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
      .yx-cross .cross-link{border:0;padding:3px 0;color:var(--dsw-alias-label-secondary,currentColor);font-size:12px}
      .yx-cross .cross-link:hover{color:inherit;text-decoration:underline}
      .yx-cross .cross-hit{border-bottom:1px solid var(--edge);padding:12px 0}
      .yx-cross .cross-open,.yx-cross .cross-cell-open{display:block;width:100%;text-align:left;border:0;padding:4px;border-radius:4px}
      .yx-cross .cross-open:hover,.yx-cross .cross-cell-open:hover,.yx-cross .cross-field:hover{background:var(--dsw-alias-bg-tertiary,color-mix(in srgb,currentColor 7%,transparent))}
      .yx-cross .cross-file{display:block;font-size:13px;font-weight:600;overflow-wrap:anywhere}
      .yx-cross .cross-open-icon{float:inline-end;margin-inline-start:10px;color:var(--dsw-alias-label-secondary,currentColor);font-size:16px}
      .yx-cross .cross-location{display:block;font-size:12px;color:var(--dsw-alias-label-secondary,currentColor);margin:3px 0 6px}
      .yx-cross .cross-snippet,.yx-cross .cross-cell-open{font-size:14px;line-height:1.55;white-space:pre-wrap;overflow-wrap:anywhere}
      .yx-cross mark{background:color-mix(in srgb,#d5a542 32%,transparent);color:inherit;font-weight:650;border-radius:2px}
      .yx-cross .cross-hit details{margin:4px 0 0 4px}.yx-cross .cross-hit summary{width:fit-content;cursor:pointer;font-size:12px;color:var(--dsw-alias-label-secondary,currentColor)}
      .yx-cross .cross-data{display:grid;grid-template-columns:minmax(56px,28%) minmax(0,1fr) auto;align-items:start;gap:7px;padding:7px 0;border-bottom:1px solid var(--edge)}
      .yx-cross .cross-data small{overflow-wrap:anywhere}.yx-cross .cross-data .cross-link{align-self:start}
      .yx-cross .cross-cell-open{padding:0 3px;font-size:13px}
      .yx-cross .cross-fields{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(160px,100%),1fr));gap:2px 10px;padding:6px 0}
      .yx-cross label.cross-field{display:flex;align-items:center;gap:7px;padding:8px 5px;overflow-wrap:anywhere;cursor:pointer}
      .yx-cross .cross-field input,.yx-cross .yx-check input{width:15px;height:15px;min-height:0;flex:none}
      .yx-cross .cross-paging{margin:12px 0;width:100%}
      .yx-cross .cross-selected{font-size:13px;overflow-wrap:anywhere}
      .yx-cross .cross-message{padding:12px 0}
      @container (max-width:700px){.yx-cross .cross-layout[data-panel=true]{grid-template-columns:minmax(0,1fr)}
        .yx-cross .cross-layout[data-panel=true] .cross-main{display:none}.yx-cross .cross-panel{border:0}}
    `
    function columnLetter(index) {
      let value=index+1,label=""
      while(value){value--;label=String.fromCharCode(65+value%26)+label;value=Math.floor(value/26)}
      return label
    }
    function matchSnippet(value,query) {
      const text=String(value??""),needle=query.toLocaleLowerCase(),at=text.toLocaleLowerCase().indexOf(needle)
      const start=Math.max(0,at-55),end=Math.min(text.length,Math.max(start+190,at+query.length+50))
      return h("span",{className:"cross-snippet"},start>0?"…":"",
        at<0?text.slice(start,end):h(React.Fragment,null,text.slice(start,at),h("mark",null,text.slice(at,at+query.length)),text.slice(at+query.length,end)),
        end<text.length?"…":"")
    }
    function SearchHit({row,headings,query,open,copy,busy}) {
      const j=row.matched_columns[0],place=col=>columnLetter(col)+row.row_index
      return h("article",{className:"cross-hit"},
        h("button",{type:"button",className:"cross-open",disabled:busy,onClick:()=>open(row,j),
          title:"打开 "+row.file_name+" · "+row.sheet_name+"!"+place(j),"aria-label":"打开 "+row.relative_path+" · "+row.sheet_name+"!"+place(j)},
          h("span",{className:"cross-open-icon","aria-hidden":true},"↗"),
          h("span",{className:"cross-file"},row.relative_path||row.file_name),
          h("span",{className:"cross-location"},row.sheet_name+" · "+place(j)+(headings[j]?" · "+headings[j]:"")),
          matchSnippet(row.row_values[j],query)),
        h("details",null,h("summary",null,"查看整行 · "+row.row_values.length+" 列"),
          ...row.row_values.map((v,i)=>h("div",{className:"cross-data",key:i},
            h("small",null,place(i),headings[i]?" · "+headings[i]:""),
            h("button",{type:"button",className:"cross-cell-open",title:"在源文件中定位 "+place(i),disabled:busy,onClick:()=>open(row,i)},v||"（空）"),
            h("button",{type:"button",className:"cross-link","aria-label":"复制 "+place(i),onClick:()=>copy(v,place(i)),disabled:busy},"复制")))))
    }
    function HeaderPicker({headers,selected,onApply,onClose}) {
      const [query,setQuery]=useState(""),[draft,setDraft]=useState(()=>new Set(selected))
      const visible=headers.filter(name=>name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
      function toggle(names,on) {
        setDraft(previous=>{
          const next=new Set(previous)
          for(const name of names){if(on)next.add(name);else next.delete(name)}
          return next
        })
      }
      return h(React.Fragment,null,h("div",{className:"cross-toolbar"},
        h("input",{type:"search","aria-label":"筛选表头",placeholder:"搜索表头",value:query,onChange:e=>setQuery(e.target.value)}),
        h("div",{className:"cross-filter-actions"},h("small",null,visible.length+" 个表头"),
          h("button",{className:"cross-link",type:"button",disabled:!visible.length,onClick:()=>toggle(visible,true)},query?"选中筛选结果":"全选"),
          h("button",{className:"cross-link",type:"button",disabled:!visible.some(k=>draft.has(k)),onClick:()=>toggle(visible,false)},query?"取消筛选结果":"清空"))),
        h("div",{className:"cross-scroll"},visible.length?h("div",{className:"cross-fields"},...visible.map(name=>
          h("label",{className:"cross-field",key:name},h("input",{type:"checkbox",checked:draft.has(name),onChange:e=>toggle([name],e.target.checked)}),name))):
          h("p",{className:"cross-message"},"未找到匹配的表头。")),
        h("footer",{className:"cross-foot"},h("small",null,"已选 "+draft.size+" / "+headers.length),
          line(button("取消",onClose),button("应用表头",()=>onApply(headers.filter(k=>draft.has(k))),false,true))))
    }
    function Search(props) {
      const call=desktopCall(props,"search"),act=useAction()
      const [folder,setFolder]=useState(""),[scan,setScan]=useState(null),[selected,setSelected]=useState([])
      const [keyword,setKeyword]=useState(""),[limit,setLimit]=useState("300"),[hits,setHits]=useState(null),[shown,setShown]=useState(30)
      const [format,setFormat]=useState(true),[out,setOut]=useState(null),[copied,setCopied]=useState("")
      const [panel,setPanel]=useState(""),panelTitle=useRef(null),openButton=useRef(null)
      const headers=scan?.headers||[]
      useEffect(()=>{if(panel)panelTitle.current?.focus({preventScroll:true})},[panel])
      function showPanel(name,trigger){openButton.current=trigger;setPanel(name)}
      function closePanel(){setPanel("");requestAnimationFrame(()=>openButton.current?.focus({preventScroll:true}))}
      function clearHits(){setHits(null);setCopied("");setShown(30);if(panel==="results")setPanel("")}
      function changeFolder(value){setFolder(value);setScan(null);setSelected([]);setOut(null);setPanel("");clearHits()}
      async function scanFolder(path){
        changeFolder(path)
        setScan(await call("scan",{folder:path.trim()}))
      }
      async function searchRows(trigger){
        const n=Number(limit)
        if(!Number.isInteger(n)||n<1||n>2000)throw Error("结果上限可填 1 至 2000 的整数。")
        const result=await call("search",{folder:folder.trim(),query:keyword.trim(),limit:n})
        setCopied("");setShown(30);setHits(result);showPanel("results",trigger)
      }
      const open=(row,col)=>act.run(()=>call("open",{path:row.path,sheet:row.sheet_name,cell:columnLetter(col)+row.row_index}))
      const copy=(value,cell)=>act.run(async()=>{await copyCell(value);setCopied("已复制 "+cell)})
      const msg=act.error?h("p",{role:"alert",className:"cross-message"},act.error):act.busy?h("p",{role:"status",className:"cross-message yx-muted"},"正在处理…"):null
      return h("div",{className:"yx yx-cross"},h("style",null,css+crossStyle),
        h("div",{className:"cross-layout","data-panel":!!panel},h("main",{className:"cross-main"},
          h("h1",null,"跨 Excel 检索与合并"),
          h("section",null,h(NativePath,{label:"搜索与合并的文件夹",value:folder,onChange:changeFolder,
            placeholder:"输入目录路径，或选择文件夹",folderOnly:true,busy:act.busy,
            pick:()=>act.run(async()=>{const path=await pickExcelPath("folder");if(path)await scanFolder(path)}),
            tail:button("扫描目录",()=>act.run(()=>scanFolder(folder)),act.busy||!folder.trim())}),
            scan&&h("small",{role:"status"},"已扫描 "+scan.files.length+" 个 Excel 文件 · "+headers.length+" 个表头")),
          h("section",null,h("h3",null,"跨文件检索"),
            h("form",{onSubmit:e=>{e.preventDefault();const trigger=e.nativeEvent.submitter||document.activeElement;if(folder.trim()&&keyword.trim())act.run(()=>searchRows(trigger))}},
              h("div",{className:"cross-form"},edit("关键词",keyword,v=>{setKeyword(v);clearHits()},{disabled:act.busy,placeholder:"输入要搜索的文字"}),
                edit("结果上限",limit,v=>{setLimit(v);clearHits()},{type:"number",required:true,min:1,max:2000,step:1,disabled:act.busy})),
              line(h("button",{type:"submit",className:"yx-main",disabled:act.busy||!folder.trim()||!keyword.trim()},"搜索"),
                hits&&panel!=="results"&&button("查看搜索结果（"+hits.items.length+"）",e=>showPanel("results",e.currentTarget))))),
          h("section",null,h("h3",null,"按表头合并"),
            headers.length?h(React.Fragment,null,
              h("p",{className:"cross-selected"},selected.length?selected.slice(0,4).join("、")+(selected.length>4?" 等 "+selected.length+" 列":""):"共 "+headers.length+" 个可选表头"),
              line(button("选择表头",e=>showPanel("headers",e.currentTarget),act.busy))):
              h("small",null,scan?"目录中没有可合并的表头。":"扫描目录后可选择要合并的列。"),
            check("保留单元格格式",format,v=>{setFormat(v);setOut(null)},act.busy),
            line(button("合并",()=>act.run(async()=>setOut(await call("merge",{folder:folder.trim(),headers:selected,keepFormat:format}))),act.busy||!selected.length,true)),
            out&&h("small",{role:"status"},"已合并 "+out.rowCount+" 行 · "+out.columnCount+" 列"),h(ResultsFile,{result:out,call,act})),!panel&&msg),
          panel&&h("aside",{className:"cross-panel","aria-label":panel==="results"?"搜索结果":"选择表头",
            onKeyDown:e=>{if(e.key==="Escape"){e.preventDefault();closePanel()}}},
            h("div",{className:"cross-head"},h("div",null,h("h2",{ref:panelTitle,tabIndex:-1},panel==="results"?"搜索结果":"选择表头"),
              h("small",null,panel==="results"?"“"+hits.query+"” · 命中 "+hits.items.length+" 行 · 已扫描 "+hits.scanned_rows+" 行"+(hits.truncated?" · 已达上限":""):"勾选要写入合并文件的列")),
              button("关闭",closePanel)),
            panel==="headers"?h(HeaderPicker,{headers,selected,onClose:closePanel,onApply:values=>{setSelected(values);setOut(null);closePanel()}}):
              h("div",{className:"cross-scroll"},hits.items.length?
                hits.items.slice(0,shown).map(row=>h(SearchHit,{key:JSON.stringify([row.path,row.sheet_name,row.row_index]),row,
                  headings:hits.sheet_headers?.[row.relative_path]?.[row.sheet_name]||[],query:hits.query,busy:act.busy,open,copy})):
                h("p",{className:"cross-message"},"没有找到匹配内容。"),
                hits.items.length>shown&&h("button",{type:"button",className:"cross-paging",onClick:()=>setShown(v=>v+30)},"显示更多结果")),
            panel==="results"&&(copied||msg)&&h("div",{className:"cross-foot"},msg||h("small",{role:"status"},copied)))))
    }
    function GroupPicker({rpc,selectGroup,disabled,onMembership,project}) {
      const [account,setAccount]=useState(null),[groups,setGroups]=useState([]),[query,setQuery]=useState("")
      const [user,setUser]=useState(""),[password,setPassword]=useState(""),action=useAction()
      function updateGroups(rows){setGroups(rows);onMembership(rows.map(row=>row.id))}
      const list=async()=>{try{updateGroups((await rpc("feishu",{op:"groups"})).groups)}catch(e){updateGroups([]);throw e}}
      useEffect(()=>{let active=true
        action.run(async()=>{const a=await rpc("feishu",{op:"account"}).catch(e=>{if(active)setAccount({bound:false});throw e});if(active)setAccount(a)
          if(a.bound){const g=await rpc("feishu",{op:"groups"});if(active)updateGroups(g.groups)}})
        return()=>{active=false}
      },[])
      if(!account)return frame({},h("p",{role:"status"},"正在检查 memoQ 登录状态…"))
      if(!account?.bound)return frame({error:action.error},h("form",{"aria-busy":action.busy,onSubmit:e=>{e.preventDefault();action.run(async()=>{
        const a=await rpc("feishu",{op:"login",username:user.trim(),password});setPassword("");setAccount(a);await list()
      })}},edit("memoQ 账号",user,setUser,{autoComplete:"username",required:true,disabled:action.busy}),edit("密码",password,setPassword,{type:"password",autoComplete:"current-password",required:true,disabled:action.busy}),
        h("button",{type:"submit",className:"yx-main",disabled:action.busy||!user.trim()||!password},action.busy?"正在登录…":"登录公司账号")))
      return frame(action,h("section",null,h("small",null,account.username),edit("查找群聊",query,setQuery,{placeholder:"输入群名"}),
        h("div",{className:"yx-scroll yx-stack"},...groups.filter(g=>g.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())).map(g=>
          h("button",{key:g.id,type:"button","aria-current":g.id===project?.groupId?"page":undefined,disabled:disabled||action.busy,onClick:()=>selectGroup(g)},g.name))),
        line(button("刷新",()=>action.run(list),action.busy),button("退出账号",()=>action.run(async()=>{
          await rpc("feishu",{op:"logout"});setAccount({bound:false});updateGroups([])
        }),action.busy))))
    }
    function byteText(n){
      if(n>=1024**3)return (n/1024**3).toFixed(2)+" GB"
      if(n>=1024**2)return (n/1024**2).toFixed(1)+" MB"
      if(n>=1024)return Math.round(n/1024)+" KB"
      return Math.round(n||0)+" B"
    }
    async function base64(blob){
      const bytes=new Uint8Array(await blob.arrayBuffer())
      let binary=""
      for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192))
      return btoa(binary)
    }
    const groupJobs=new Map(),knownGroups=new Map(),updates=new Set()
    let revision=0
    function changed(){revision++;for(const listener of updates)listener()}
    function subscribe(listener){updates.add(listener);return ()=>updates.delete(listener)}
    function jobs(id){
      if(!groupJobs.has(id))groupJobs.set(id,[])
      return groupJobs.get(id)
    }
    function groupRpc(ctx,sessionId,method,args){
      return ctx.connection.rpc.call("/api","yeehe/"+method,{...args,sessionId}).then(reply=>{
        if(!reply.ok)throw Error(reply.error?.message||"操作失败")
        return reply.value
      })
    }
    // DSH's desktop picker inserts a structured reference chip. Browser drops and
    // pasted attachments enter its upload registry. Plain typed @text stays text.
    function describeInput(input,attachments){
      const state=input.state.getSnapshot(),files=[]
      let cursor=0,words=""
      for(const chip of state.occurrences){
        if(chip.source!=="reference"||chip.appearance!=="file"||chip.invalid)continue
        words+=state.draft.slice(cursor,chip.offset)
        cursor=chip.offset+chip.length
        files.push({name:chip.label,reference:chip.ref})
      }
      words+=state.draft.slice(cursor)
      for(const draft of attachments)files.push({name:draft.file.name,draft})
      return {words:words.trim(),files}
    }
    async function prepareSource(ctx,sessionId,file){
      if(file.reference)return {reference:file.reference}
      const upload=ctx.conversation.fileUploads.getSnapshot()[file.draft.id]
      if(file.draft.kind==="file"&&upload?.status==="ready")return {receiptId:upload.receiptId}
      // Native image receipts may refer to resized pixels. Transfer original bytes.
      const blob=file.draft.file,call=args=>groupRpc(ctx,sessionId,"feishu",args)
      const {id,blockSize}=await call({op:"begin",name:file.name,size:blob.size})
      try{
        for(let offset=0;offset<blob.size;offset+=blockSize)
          await call({op:"chunk",id,offset,content:await base64(blob.slice(offset,offset+blockSize))})
        return {id,staged:true}
      }catch(e){await call({op:"discard",id}).catch(()=>{});throw e}
    }
    async function deliver(job,ctx,sessionId){
      if(job.running)return
      job.running=true;job.status="正在准备";job.error="";changed()
      const call=args=>groupRpc(ctx,sessionId,"feishu",args)
      try{
        job.source??=await prepareSource(ctx,sessionId,job.file)
        if(job.source.id)job.id=job.source.id
        // A lost RPC reply can leave a confirmed transfer with its staged bytes
        // already released. Consult the receipt before asking for those bytes again.
        let progress=job.submitted?await call({op:"status",id:job.id}):null
        if(progress?.status!=="sent"){
          job.submitted=true
          await call({op:"sendAttachment",id:job.id,...job.source})
          progress=null
        }
        while(progress?.status!=="sent"){
          progress=await call({op:"status",id:job.id})
          if(progress.status==="failed")throw Error(progress.error||"发送失败")
          if(progress.status==="sent")break
          job.status=progress.status==="finalizing"?"正在发送到群":"正在上传"
          job.size=progress.size??job.size;job.bytes=progress.uploaded||0;job.speed=progress.speed||0;changed()
          await new Promise(resolve=>setTimeout(resolve,750))
        }
        job.status="已发送";job.bytes=job.size
        if(job.file.draft)ctx.conversation.releaseDraftAttachment(job.file.draft.id)
        delete job.file;delete job.source;delete job.retry
      }catch(e){job.status="发送失败";job.error=e.message}
      finally{job.running=false;changed()}
    }
    function installGroupSubmit(ctx){
      const service=ctx.conversation,original=service.sendSession
      // The native send button, Enter and accelerated Enter converge on this
      // versioned DSH sink. Scope decisions use the destination Session, never focus.
      const previous=Object.getOwnPropertyDescriptor(service,"sendSession")
      Object.defineProperty(service,"sendSession",{configurable:true,writable:true,value:async function(session,text,ids,mode,signal,accept){
        const normal=()=>original.call(this,session,text,ids,mode,signal,accept)
        const id=session.sessionId,binding=ctx.sessions.binding(id)
        if(!binding)return normal()
        const input=service.input.for(binding.ctx)
        const {files,words}=describeInput(input,service.resolveDraftAttachments(ids))
        if(!files.length)return normal()
        let project=knownGroups.get(id)
        if(!project){
          project=await groupRpc(ctx,id,"workbench",{op:"get"})
          if(project?.module!=="feishu")return normal()
          knownGroups.set(id,project)
        }
        if(words){
          // Bind copies to the exact requestId minted by native beginSubmission.
          // The human message and every later queued turn keep their own inputs.
          let submission
          const scoped=new Proxy(session,{get(target,key){
            if(key==="beginSubmission")return spec=>(submission=target.beginSubmission(spec))
            if(key==="prompt")return async(content,delivery,abort,requestId)=>{
              try{
                for(const file of files){
                  const source=await prepareSource(ctx,id,file)
                  await groupRpc(ctx,id,"feishu",{op:"prepareAttachment",requestId,...source})
                }
              }catch(e){submission?.abandon();throw e}
              return target.prompt(content,delivery,abort,requestId)
            }
            const value=Reflect.get(target,key,target)
            return typeof value==="function"?value.bind(target):value
          }})
          return original.call(this,scoped,text,ids,mode,signal,accept)
        }
        for(const file of files){
          const job={id:crypto.randomUUID(),name:file.name,file,status:"待发送",size:file.draft?.file.size||0,bytes:0}
          job.retry=()=>deliver(job,ctx,id)
          jobs(id).push(job)
          // Keep the original draft objects until Feishu acknowledges receipt.
          // SessionInput removes accepted IDs from the composer independently.
        }
        const batch=jobs(id).slice(-files.length)
        changed();accept?.()
        void (async()=>{for(const job of batch)await job.retry()})()
        return {kind:"success"}
      }})
      return ()=>{if(previous)Object.defineProperty(service,"sendSession",previous);else delete service.sendSession}
    }
    function GroupActivity({project,sessionId=project.sessionId,rpc}){
      const [previous,setPrevious]=useState([])
      React.useSyncExternalStore(subscribe,()=>revision)
      React.useLayoutEffect(()=>{knownGroups.set(sessionId,project)},[sessionId,project])
      useEffect(()=>{
        let live=true
        rpc("workbench",{module:"feishu",op:"tasks"}).then(rows=>{if(live)setPrevious(rows.filter(t=>t.title.startsWith("发送 · ")))})
          .catch(()=>{})
        return ()=>{live=false}
      },[sessionId])
      const current=jobs(sessionId),ids=new Set(current.map(j=>j.id))
      const entries=[...previous.filter(t=>!ids.has(t.id)).reverse().map(t=>({id:t.id,name:t.title.slice(5),status:t.status==="completed"?"已发送":"发送未完成"})),...current]
      if(!entries.length)return null
      return h("div",{className:"yx","aria-label":"文件发送记录",style:{width:"min(100%, 840px)",marginInline:"auto",padding:"8px 16px"}},h("style",null,css),
        ...entries.map(job=>h("div",{key:job.id,className:"yx-file"},line(h("strong",null,job.name),
          h("small",{role:"status"},job.status+(job.speed&&job.status==="正在上传"?" · "+byteText(job.speed)+"/s":"")),
          job.error&&button("重试",job.retry,job.running)),
          job.running&&h("progress",{value:job.bytes,max:Math.max(1,job.size),"aria-label":"上传进度"}),
          job.error&&h("small",{role:"alert"},job.error))))
    }
    function apply(ctx){
      ctx.slots.inject("yeehe.workbench.groups",()=>ctx.slots.register({name:"yeehe.workbench.groups",id:"feishu"},GroupPicker))
      ctx.inject(["conversation","sessions","connection"],scope=>scope.effect(()=>installGroupSubmit(scope),"飞书群输入分流"))
      ctx.effect(()=>ctx.slots.registerFactory({name:"yeehe.feishu.activity",scope:"session"},props=>h(GroupActivity,{...props,key:props.sessionId})),"飞书文件回执")
      const components={diff:Diff,search:Search}
      ctx.slots.inject("yeehe.workbench.desktop",()=>{
        for(const id of ["diff","search"])ctx.slots.register({name:"yeehe.workbench.desktop",id},components[id])
      })
      for(const [id,component] of Object.entries(components)){
        ctx.slots.inject("yeehe.workbench.tool",()=>ctx.slots.register({name:"yeehe.workbench.tool",id},component))
      }
    }
    return {inject:["slots"],apply}
  }
})
