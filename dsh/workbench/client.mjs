window.__ModuleLoader__.load({
  id:"@yeehe/dsh-workbench",
  factory(require) {
    const React = require("react");
    const icons = require("@deepseek-ai/dsh-client-ui-primitives");
    const {createElement:h,useState,useEffect,useRef} = React;
    const ProjectContext=React.createContext(null);
    const modules = {
      translate:{name:"AI 翻译",
        // 文 and A share the same baseline grid as the bird sprite.
        ink:"M5 1h2v2h4v2H9L8 7 7 8l3 2-1 1-3-2-4 3-1-1 4-4-2-2h2l1 1 1-2H1V3h4z",
        accent:"M11 6h2v2h1v3h1v4h-2v-2h-3v2H8v-4h1V8h2z M11 9v2h2V9z"},
      review:{name:"AI 审校",
        ink:"M2 1h9v1h1v1h1v4h-2V4H9V3H4v10h3v2H2z M5 5h4v1H5z M5 8h3v1H5z",
        accent:"M6 10h2v2h2v-2h2V8h2V6h2v3h-2v2h-2v2h-2v2H8v-2H6z"},
      preprocess:{name:"文件预处理",
        ink:"M1 2h14v4h-2v2h-2v2H9v2H7V9H5V7H3V5H1z M3 4v1h2v2h2v1h2V7h2V5h2V4z",
        accent:"M6 12h4v2H6z M6 15h2v1H6z"},
      diff:{name:"Diff 对比",desktop:true,
        ink:"M1 2h14v12H1z M3 4v8h4V4z M8 4v8h5V4z",
        accent:"M3 7h3v2H3z M10 6h1v1h2v2h-2v1h-1V9H8V7h2z"},
      search:{name:"跨 Excel 检索与合并",desktop:true,
        ink:"M1 2h11v4h-2V5H6v2h1v1H6v2h1v2H1z M3 5v2h2V5z M3 8v2h2V8z",
        accent:"M9 6h4v1h1v1h1v4h-1v1l2 2-1 1-3-3H9v-1H8v-1H7V8h1V7h1z M10 8H9v3h1v1h2v-1h1V8z"},
      feishu:{name:"飞书文件传输",
        ink:"M4 5h11v9H3V8h2v4h8V8l-3 2H8L5 7H4z M6 7l3 2 3-2z",
        accent:"M2 2h7v2H2z M0 5h3v2H0z M0 9h2v2H0z"},
    };
    function ToolIcon({tool,size=16}) {
      return h("svg",{width:size,height:size,viewBox:"0 0 16 16",fill:"currentColor",fillRule:"evenodd",
        shapeRendering:"crispEdges","aria-hidden":true,focusable:"false","data-yh-tool-icon":""},
        h("path",{d:tool.ink}),
        h("path",{d:tool.accent,fill:"color-mix(in srgb, #e45963 68%, currentColor)"}));
    }
    const stateNames = {running:"进行中",completed:"已完成",failed:"失败",interrupted:"已中断",pending:"待处理"};
    const styles = `
      .yw {--yw-bg:var(--dsw-alias-bg-base,Canvas);--yw-ink:var(--dsw-alias-label-primary,CanvasText);
        --yw-sub:var(--dsw-alias-label-secondary,color-mix(in srgb,var(--yw-ink) 68%,var(--yw-bg)));
        --yw-edge:color-mix(in srgb,var(--yw-ink) 17%,var(--yw-bg));--yw-tint:color-mix(in srgb,var(--yw-ink) 4%,var(--yw-bg));
        --yw-hover:color-mix(in srgb,var(--yw-ink) 8%,var(--yw-bg));--yw-round:8px;
        height:100%;min-height:0;color:var(--yw-ink);background:var(--yw-bg);font:inherit;font-size:14px;line-height:1.55;}
      .yw *{box-sizing:border-box}.yw .yw-layout{display:flex;height:100%;min-height:0;overflow:hidden}
      .yw-rail{flex:0 0 clamp(176px,19%,246px);padding:22px 12px;background:var(--yw-tint);border-inline-end:1px solid var(--yw-edge);overflow:auto}
      .yw-railhead,.yw-top,.yw-between,.yw-group,.yw-inline,.yw-controls{display:flex;align-items:center;gap:8px}
      .yw-railhead,.yw-top,.yw-between{justify-content:space-between}.yw-railhead{padding:0 6px 12px}.yw-group,.yw-controls,.yw-inline{flex-wrap:wrap}
      .yw-stage{flex:1;min-width:0;overflow:auto}.yw-inner{max-width:990px;margin:0 auto;padding:clamp(20px,3.4vw,48px) clamp(18px,4vw,54px) 48px}
      .yw h1,.yw h2,.yw h3,.yw p{margin:0}.yw h1{font-size:clamp(21px,2vw,27px);line-height:1.35;font-weight:650;letter-spacing:-.035em;overflow-wrap:anywhere}
      .yw h2{font-size:16px;font-weight:650}.yw h3{font-size:14px;font-weight:620}.yw .yw-muted,.yw small{color:var(--yw-sub)}
      .yw .yw-caption{font-size:12px;font-weight:600;color:var(--yw-sub)}
      .yw button,.yw input,.yw select,.yw textarea{font:inherit;color:inherit}
      .yw button,.yw .yw-btn{cursor:pointer;background:var(--yw-bg);border:1px solid var(--yw-edge);border-radius:var(--yw-round);padding:5px 11px;font-weight:540}
      .yw button:enabled:hover{background:var(--yw-hover)}.yw button:disabled{opacity:.45;cursor:default}
      .yw .yw-primary{background:var(--yw-ink);border-color:var(--yw-ink);color:var(--yw-bg);font-weight:620}
      .yw .yw-primary:enabled:hover{background:color-mix(in srgb,var(--yw-ink) 85%,var(--yw-bg))}
      .yw .yw-icon{width:30px;height:30px;padding:0;display:inline-grid;place-items:center;font-size:18px}
      .yw .yw-project{display:block;width:100%;text-align:left;background:transparent;border:1px solid transparent;padding:7px 10px;margin-bottom:3px;overflow-wrap:anywhere}
      .yw .yw-project[aria-current=true]{font-weight:650;border-color:var(--yw-edge);background:var(--yw-bg)}
      .yw input:not([type=checkbox]):not([type=radio]),.yw textarea,.yw select{background:var(--yw-bg);border:1px solid var(--yw-edge);border-radius:var(--yw-round);padding:7px 9px;min-width:0;max-width:100%}
      .yw textarea{resize:vertical;min-height:62px}.yw :is(button,input,textarea,select):focus-visible{outline:2px solid var(--yw-ink);outline-offset:2px}
      .yw .yw-field{display:grid;gap:5px;margin-bottom:12px;min-width:0}.yw .yw-field>span{font-size:12px;font-weight:600;color:var(--yw-sub)}
      .yw .yw-block{display:grid;gap:12px;margin-top:22px}.yw .yw-new{display:grid;gap:8px;padding:8px 5px 14px}
      .yw .yw-empty{display:grid;align-content:center;justify-items:start;min-height:min(45vh,360px);gap:12px}
      .yw .yw-path{overflow-wrap:anywhere;color:var(--yw-sub);font-size:12px;margin:6px 0 18px}
      .yw .yw-tabs{display:inline-flex;gap:2px;padding:3px;border-radius:9px;background:var(--yw-tint);border:1px solid var(--yw-edge)}
      .yw .yw-tabs button{background:transparent;border:1px solid transparent;padding:3px 12px}
      .yw .yw-tabs button[aria-pressed=true]{background:var(--yw-bg);border-color:var(--yw-edge);font-weight:630}
      .yw .yw-divider{border-top:1px solid var(--yw-edge);margin:22px 0}
      .yw .yw-content{min-width:0}.yw .yw-content:empty{display:none}
      .yw .yw-report{flex:0 1 clamp(300px,38%,700px);overflow:auto;border-inline-start:1px solid var(--yw-edge);padding:22px 18px;min-width:240px}
      .yw .yw-report .yw-railhead{padding:0 0 12px}.yw .yw-task{display:flex;width:100%;justify-content:space-between;align-items:center;gap:10px;text-align:left}
      .yw .yw-task span:first-child{overflow-wrap:anywhere}.yw .yw-task small{flex:none}
      .yw .yw-notice{margin:12px 0;padding:7px 10px;border-inline-start:3px solid currentColor;overflow-wrap:anywhere}
      .yw .yw-grid{display:grid;gap:0 14px;grid-template-columns:repeat(auto-fit,minmax(min(185px,100%),1fr))}
      .yw .yw-cloud{width:100%;overflow-wrap:anywhere}.yw .yw-chatbar{display:grid;gap:8px}.yw .yw-chatbar textarea{width:100%}
      @container (max-width:760px){.yw-rail{flex-basis:150px}.yw .yw-report{position:absolute;inset:0 0 0 auto;width:min(100%,470px);background:var(--yw-bg);z-index:2;box-shadow:-4px 0 20px #0002}}
      @container (max-width:485px){.yw .yw-layout{flex-direction:column}.yw-rail{flex:0 0 auto;width:auto;max-height:30%;border-inline-end:0;border-bottom:1px solid var(--yw-edge);padding:8px}.yw .yw-inner{padding:15px}.yw .yw-railhead{padding-bottom:4px}}
    `;
    const previewStyles=`
      .yt-group-hint{margin:0 auto 12px;padding:0 16px;text-align:center;color:var(--yt-muted);font:inherit}
      .yt-shell{--yt-page:var(--dsw-alias-bg-base,Canvas);--yt-ink:var(--dsw-alias-label-primary,CanvasText);--yt-muted:var(--dsw-alias-label-secondary,GrayText);--yt-line:var(--dsw-alias-border-l3,color-mix(in srgb,currentColor 15%,transparent));display:flex;height:100%;min-height:0;min-width:0;position:relative;isolation:isolate;color:var(--yt-ink);background:var(--yt-page);container-type:inline-size}
      .yt-shell *{box-sizing:border-box}.yt-projects{flex:0 0 clamp(154px,17.5%,214px);min-height:0;overflow-y:auto;padding:18px 9px;background:color-mix(in srgb,var(--yt-ink) 3%,var(--yt-page));border-inline-end:1px solid var(--yt-line)}
      .yt-railhead{display:flex;align-items:center;justify-content:space-between;padding:0 7px 12px}.yt-railhead h2{margin:0;font-family:inherit;font-size:14px;line-height:1.4;font-weight:600}
      .yt-projects button{appearance:none;font:inherit;cursor:pointer;border:0;color:inherit;background:transparent;border-radius:7px}.yt-railhead button{width:26px;height:26px;display:grid;place-items:center;color:var(--yt-muted);font-size:18px}
      .yt-projects button:hover,.yt-project[aria-current=page]{background:color-mix(in srgb,var(--yt-ink) 8%,transparent)}
      .yt-project{display:flex;align-items:center;gap:9px;width:100%;padding:9px 10px;text-align:start;font-size:13px}.yt-project span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .yt-projects button:focus-visible,.yt-create input:focus-visible{outline:2px solid var(--dsw-alias-focus-ring,Highlight);outline-offset:-2px}
      .yt-create{display:grid;gap:5px;margin:0 2px 9px}.yt-create input{background:var(--yt-page);color:inherit;border:1px solid var(--yt-line);border-radius:6px;font:inherit;width:100%;padding:6px}.yt-create button{font-size:12px;padding:5px;border:1px solid var(--yt-line)}.yt-create button:disabled{opacity:.5;cursor:default}
      .yt-main{min-width:0;min-height:0;display:flex;flex:1 1 0;flex-direction:column;overflow:hidden}.yt-crumb{min-height:42px;padding:8px 18px;border-block-end:1px solid var(--yt-line);display:flex;align-items:center;gap:10px;flex:none;color:var(--yt-muted);font-size:13px}.yt-crumb strong{color:var(--yt-ink);font-weight:550}
      .yt-review-head{flex-wrap:wrap;row-gap:2px}.yt-review-head strong{max-width:100%;overflow-wrap:anywhere}.yt-review-head>div{display:flex;align-items:center;flex-wrap:wrap;gap:4px;margin-inline-start:auto}
      .yt-guide-editor{min-width:0;min-height:0;flex:0 0 clamp(286px,32%,440px);overflow:auto;border-inline-start:1px solid var(--yt-line);background:var(--yt-page)}.yt-alert{position:absolute;z-index:5;bottom:8px;left:8px;max-width:300px;padding:8px;background:var(--yt-page);color:var(--dsw-alias-label-danger,CanvasText)}
      .yt-report-resizer{flex:0 0 8px;cursor:col-resize;touch-action:none;position:relative;z-index:3;outline:none}.yt-report-resizer::after{content:"";position:absolute;inset:0 3px;background:transparent}.yt-report-resizer:hover::after,.yt-report-resizer:focus-visible::after{background:var(--dsw-alias-focus-ring,Highlight)}
      .yp-language-pop:popover-open{display:flex;flex-direction:column;gap:7px;position:fixed;inset:auto;margin:0;box-sizing:border-box;padding:9px;border:1px solid var(--yt-line);border-radius:10px;color:var(--yt-ink);background:var(--yt-page);box-shadow:0 7px 22px #0003;font:inherit;font-size:13px}
      .yp-language-pop input[type=search]{box-sizing:border-box;width:100%;border:1px solid var(--yt-line);border-radius:6px;background:transparent;color:inherit;padding:6px 8px;font:inherit}
      .yp-language-list{overflow:auto;min-height:0}.yp-language-list label,.yp-language-list button{display:flex;align-items:center;gap:8px;padding:6px 8px;cursor:pointer;overflow-wrap:anywhere}.yp-language-list label:hover{background:var(--dsw-alias-interactive-bg-hover)}.yp-language-list input{accent-color:var(--yt-ink)}
      .yp-options{margin:auto;width:min(390px,90vw);padding:20px;border:1px solid var(--yt-line);border-radius:12px;color:var(--yt-ink);background:var(--yt-page)}
      .yp-options::backdrop{background:#0006}.yp-options form{display:grid;gap:12px}.yp-options :is(input,select,textarea){width:100%;background:var(--yt-page);color:inherit;border:1px solid var(--yt-line);border-radius:6px;padding:7px;font:inherit}.yp-options footer{display:flex;justify-content:end;gap:10px}
      .yp-options.yp-library-picker{height:min(560px,calc(100dvh - 24px));max-height:calc(100dvh - 24px);padding:0;overflow:hidden}
      .yp-library-picker form{height:100%;margin:0;display:flex;flex-direction:column;gap:0}
      .yp-library-picker form>strong{flex:none;padding:16px 20px 12px}
      .yp-library-body{flex:1;min-height:0;display:flex;flex-direction:column;gap:10px;overflow:auto;overscroll-behavior:contain;padding:0 20px 10px}
      .yp-library-body>*{flex:none;min-width:0}
      .yp-library-body .yp-library-results{flex:1;min-height:2rem;overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable;overflow-wrap:anywhere}
      .yp-library-body select[size]{flex:1;min-height:4rem}
      .yp-library-picker form>p[role=alert]{flex:none;margin:0;padding:4px 20px;max-height:4em;overflow:auto;overflow-wrap:anywhere}
      .yp-library-picker footer{flex:none;padding:12px 20px;border-top:1px solid var(--yt-line)}
      .yt-shell .yp-action,.yt-crumb button,.yp-options footer button{appearance:none;border:0;background:transparent;font:inherit;color:var(--yt-muted);border-radius:7px;padding:5px 7px;cursor:pointer}.yt-shell .yp-action{font-size:12px;white-space:nowrap;max-width:11em;text-overflow:ellipsis;overflow:hidden}.yt-shell .yp-action:hover,.yt-crumb button:hover,.yp-options footer button:hover{background:var(--dsw-alias-interactive-bg-hover);color:var(--yt-ink)}.yp-options footer button[type=submit]{background:var(--yt-ink);color:var(--yt-page);padding-inline:14px}
      .yt-question{margin:0 10px 24px;text-align:center;font-size:clamp(23px,3vw,32px);font-weight:600;letter-spacing:-.035em}
      .yt-main :has(>[data-slot="conversation.input.left"] .yp-action){flex-wrap:wrap;min-width:0;row-gap:3px}
      .yt-main [data-slot="conversation.input.left"] .yp-action{flex-shrink:0;white-space:nowrap}
      @container (max-width:850px){.yt-projects{flex-basis:145px}.yt-guide-editor{position:absolute;inset:0 0 0 auto;width:min(80%,398px);z-index:2;box-shadow:-6px 0 18px #0002}.yt-report-resizer{display:none}}
      @container (max-width:540px){.yt-projects{flex-basis:108px;padding-inline:4px}.yt-project{padding-inline:6px;gap:4px}.yt-railhead{padding-inline:4px}.yt-crumb{padding-inline:10px}}
    `;
    function btn(label,onClick,options={}) {
      return h("button",{type:"button",onClick,...options},label);
    }
    const row = (...children) => h("div",{className:"yw-controls"},...children);
    const field = (text,control) => h("label",{className:"yw-field"},h("span",null,text),control);
    const note = text => h("p",{className:"yw-muted"},text);
    function readSelected(module) { try{return localStorage.getItem("yeehe.project."+module)}catch{return null} }
    function choose(module,id) { try{localStorage.setItem("yeehe.project."+module,id)}catch{} }
    function unwrap(result) {if(result.ok)return result.value;throw Error(result.error?.message||"请求未完成，请重试。")}
    function makeApi(ctx) {
      const rpc = async (endpoint,payload={}) => unwrap(await ctx.connection.rpc.call("/api",endpoint.startsWith("yeehe/")?endpoint:"yeehe/"+endpoint,payload));
      const action = (op,args={}) => rpc("workbench",{op,...args});
      // Both panels read the same host state. Keep the last complete result
      // visible while checking for credential or project changes on entry.
      let overview=null, reading=null, revision=0;
      const listeners=new Set();
      const retained=new Map();
      function releaseEntry(module){
        const entry=retained.get(module);
        if(entry){retained.delete(module);entry.ref.release()}
      }
      function publish(value){
        overview=value;
        for(const [module,entry] of retained)if(!value?.projects?.some(p=>p.sessionId===entry.id))releaseEntry(module);
        for(const notify of listeners)notify()
      }
      ctx.effect(()=>()=>{for(const module of retained.keys())releaseEntry(module)},"释放项目对话");
      function projectSession(module,id){
        const current=retained.get(module);
        if(current?.id===id)return current;
        releaseEntry(module);
        const ref=ctx.sessions.retain(id,{source:"controllerOperation"}),entry={id,ref,ready:false};
        retained.set(module,entry);
        entry.promise=ref.ready.then(()=>{entry.ready=true}).catch(e=>{
          if(retained.get(module)===entry)releaseEntry(module);
          throw e
        });
        return entry;
      }
      function refreshOverview(){
        if(reading)return reading;
        const version=revision;
        const request=action("overview").then(value=>{if(version===revision)publish(value)})
          .catch(e=>{if(version===revision)publish({error:e.message,projects:[]})})
          .finally(()=>{if(reading===request)reading=null});
        reading=request;
        return request;
      }
      function projectChanged(id,project){
        if(!overview?.auth?.configured)return;
        if(project?.reviewAccountId&&project.reviewAccountId!==overview.auth.accountId)return;
        // Discard any older list response that was already in flight.
        revision++;reading=null;
        const rest=overview.projects.filter(p=>p.sessionId!==id).map(p=>project?.reviewOwnerId===id&&p.reviewOwnerId===id?
          {...p,reviewProjectName:project.name}:p);
        const projects=project?[project,...rest]:rest;
        const owned=new Set(overview.projectSessionIds||overview.projects.map(p=>p.sessionId));
        if(project)owned.add(id);else owned.delete(id);
        publish({...overview,projects,projectSessionIds:[...owned]});
      }
      let opening,previewMode,previewEnabled;
      async function openPreviewProject(preview) {
        let sessionId=preview.sessionId;
        if(!sessionId){
          const created=await ctx.sessions.create({cwd:preview.cwd,sessionId:crypto.randomUUID(),agentPreset:"ptc"});
          sessionId=await action("bindTranslationPreview",{sessionId:created});
          unwrap(await ctx.remote.session.selectModel({sessionId,provider:"yeehe-preview",model:"translation-demo"}));
        }
        return sessionId;
      }
      function isTranslationPreview() {
        if(!previewMode)previewMode=action("translationPreview").then(project=>{
          previewEnabled=Boolean(project);
          return previewEnabled;
        }).catch(e=>{previewMode=null;throw e});
        return previewMode;
      }
      async function resolveTranslationPreview() {
        if(!await isTranslationPreview())return null;
        if(opening)return opening;
        opening=(async()=>{
          const preview=await action("translationPreview");
          if(!preview)return null;
          const initial=await openPreviewProject(preview);
          const projects=await action("translationPreviewProjects");
          const selected=projects.find(p=>p.sessionId===readSelected("translate"));
          return {id:selected?.sessionId||initial,projects};
        })();
        try{return await opening}finally{opening=null}
      }
      return {
        rpc,action,resolveTranslationPreview,isTranslationPreview,previewModeKnown:()=>previewEnabled,refreshOverview,projectChanged,projectSession,
        sessionList:ctx.sessions.list,
        insertGroupPrompt(id,prompt,presets){
          const binding=ctx.sessions.binding(id);
          if(!binding)return false;
          const hub=ctx.conversation.input,input=hub.for(binding.ctx);
          const {draft,occurrences}=input.state.getSnapshot();
          if(draft!==prompt&&!draft.endsWith("\n"+prompt)){
            hub.requestDraftInitialization(binding,{prompt,whenDraftExists:!occurrences.length&&presets.includes(draft)?"replace":"append"});
          }
          input.focus();
          return true;
        },
        cachedSession:(module,id)=>{const e=retained.get(module);return e?.id===id&&e?.ready?e:null},
        overview:()=>overview,subscribeOverview:fn=>{listeners.add(fn);return()=>listeners.delete(fn)},
        retainPreview:id=>ctx.sessions.retain(id,{source:"controllerOperation"}),
        async createPreview(name) {
          const folder=await action("createTranslationPreviewFolder",{name});
          const id=await openPreviewProject(folder);
          return {id,projects:await action("translationPreviewProjects")};
        },
        login:(username,password)=>action("login",{username,password}),
        async create(module,name="",groupId,folder,parent) {
          const selected = module==="feishu"?await action("groupFolder",{groupId,name}):
            folder||await (globalThis.__DSH_DIRECTORY_PICKER__?.pick() ?? ctx.uiWorkspace.pickDirectory());
          if(!selected)return null;
          const requestedId=crypto.randomUUID();
          const sessionId=await ctx.sessions.create({cwd:selected,sessionId:requestedId,
            ...(["translate","review","preprocess"].includes(module)?{agentPreset:"ptc"}:{})});
          let project;
          try{
            project=parent?await action("bindReviewChat",{module,sessionId,parentSessionId:parent.sessionId}):
              await action("bind",{module,sessionId,name:name.trim()||selected.split(/[\\/]/).filter(Boolean).pop()||selected,groupId});
          }catch(error){
            // A lost response can follow a successful commit. Never archive a bound session.
            const saved=await action("get",{sessionId});
            if(saved?.module===module&&saved.groupId===(groupId||null)&&
              (module!=="review"||saved.reviewOwnerId===(parent?.reviewOwnerId||sessionId)))return saved;
            if(!saved&&sessionId===requestedId)await ctx.workspaces.archiveSession(sessionId,{stopActivity:false});
            throw error;
          }
          if(sessionId===requestedId&&project.sessionId!==sessionId)await ctx.workspaces.archiveSession(sessionId,{stopActivity:false});
          return project;
        },
        async send(sessionId,text,openSession=true) {
          if(!text?.trim())throw Error("请输入要发送的内容。");
          await ctx.sessions.using(sessionId,{source:"controllerOperation"},async ref=>{
            const {session}=await ref.ready;
            unwrap(await session.prompt([{type:"text",text:text.trim()}],"queue"));
          });
          if(openSession)ctx.uiWorkspace.openSession(sessionId);
        },
        chat:id=>ctx.uiWorkspace.openSession(id),
        home:project=>{choose(project.module,project.sessionId);ctx.layout.selectPanel("yeehe-"+project.module+"-workbench");},
        files:async(id,query,signal)=>unwrap(await ctx.remote.workspaceFiles.search(id,{query:query?.trim()||".",excludedPaths:[],includeHidden:false,respectGitignore:true},signal)),
        nativeReport:(sessionId,r)=>ctx.sidebarRight.openTab("yeeheReport",{params:{sessionId,id:r.id,title:r.title}}),
      };
    }
    function features(api,project,extra={}) {
      const id=project?.sessionId, module=project?.module;
      const scoped=(op,args={})=>api.action(op,{...args,sessionId:id,module});
      return {
        sessionId:id,project,mode:project?.mode,sendAgent:text=>api.send(id,text),openChat:()=>api.chat(id),
        rpc:(endpoint,args={})=>api.rpc(endpoint,id?{...args,sessionId:id}:args),
        findFiles:(query,signal)=>api.files(id,query,signal),
        recordTask:task=>scoped("record",task),saveResources:resources=>scoped("resources",{resources}),...extra,
      };
    }
    function ProjectActions({project,update,onRemove,api}) {
      const [kind,setKind]=useState(""),[name,setName]=useState(project.name),[error,setError]=useState(""),[busy,setBusy]=useState(false);
      const child=project.module==="review"&&project.reviewOwnerId!==project.sessionId;
      const item=child?"对话":"项目";
      async function save(){
        setBusy(true);setError("");
        try{
          const args={module:project.module,sessionId:project.sessionId};
          if(kind==="remove"){await api.action("remove",args);onRemove(project.sessionId)}
          else {update(await api.action("rename",{...args,name}));setKind("")}
        }catch(e){setError(e.message)}finally{setBusy(false)}
      }
      return h("details",{style:{margin:"10px 0"}},h("summary",{style:{cursor:"pointer"}},"管理"+(project.groupId?"群会话":item)),
        !kind?row(!project.groupId&&btn("更改"+item+"名称",()=>{setName(project.name);setKind("rename")}),btn("删除"+item,()=>setKind("remove"))):
          h("div",{className:"yw-block"},kind==="rename"?field("新"+item+"名称",h("input",{autoFocus:true,value:name,maxLength:120,onChange:e=>setName(e.target.value)})):
            h("p",null,child?"归档「"+project.name+"」并删除本对话的任务和私有缓存。项目审校规则会保留。":
              "删除「"+project.name+"」的项目设置、任务和私有缓存，DSH 对话将归档。工作区里的源文件和导出文件会保留。"),
            row(btn("取消",()=>{setKind("");setError("")},{disabled:busy}),btn(busy?"正在处理…":kind==="remove"?"确认删除"+item:"保存名称",save,
              {disabled:busy||(kind==="rename"&&!name.trim()),className:"yw-primary"})),error&&h("p",{role:"alert",className:"yw-notice"},error)));
    }
    function ProjectTools({api,project,onChange,onRemove,renderSlot,renderFactorySlot}) {
      const [tasks,setTasks]=useState([]),[selected,setSelected]=useState(null),[report,setReport]=useState(null);
      const [error,setError]=useState("");
      const latest=useRef(null), alive=useRef(true);
      const module=project.module, id=project.sessionId;
      const action=(op,args={})=>api.action(op,{...args,module,sessionId:id});
      async function refresh(){const rows=await action("tasks");if(alive.current)setTasks(rows);return rows}
      useEffect(()=>{
        let active=true, timer;alive.current=true;
        async function check(){
          try {
            const rows=await action("tasks");if(!active)return;setTasks(rows);
            const first=rows.find(t=>t.report);
            if(first&&latest.current!==null&&first.id!==latest.current)setReport(first);
            latest.current=first?.id||"";
          }catch(e){if(active)setError(e.message)}
          if(active)timer=setTimeout(check,5000);
        }
        check();return()=>{active=false;alive.current=false;clearTimeout(timer)};
      },[id]);
      const controls=features(api,project,{
        taskId:selected?.id, recordTask:async task=>{const r=await action("record",task);await refresh();return r},
        openReport:async r=>{await action("record",{id:r.id,title:r.title,status:r.status||"completed",report:true});if(alive.current){setReport(r);latest.current=r.id}await refresh()},
        saveResources:async resources=>{const p=await action("resources",{resources});if(alive.current)onChange(p);return p},
      });
      return h(React.Fragment,null,
        h("section",{className:"yw-stage"},h("div",{className:"yw-inner"},
          h(ProjectActions,{project,update:onChange,onRemove,api}),
          h("div",{className:"yw-block"},h("div",{className:"yw-content"},renderSlot("yeehe.workbench.tool",{...controls,mode:"traditional"},{only:module}))),
          error&&h("p",{role:"alert",className:"yw-notice"},error),
          tasks.length>0&&h("section",{className:"yw-block"},h("h2",null,"最近任务"),
            ...tasks.map(t=>btn(h(React.Fragment,null,h("span",null,t.title),h("small",null,t.report?"查看报告":stateNames[t.status]||t.status)),
              ()=>{setSelected(t);if(t.report)setReport(t)}, {className:"yw-task",key:t.id}))))),
        report&&h("aside",{className:"yw-report","aria-label":"结果报告"},h("div",{className:"yw-railhead"},h("h2",null,report.title),
          btn("×",()=>setReport(null),{className:"yw-icon","aria-label":"关闭报告"})),
          renderFactorySlot("yeehe.workbench.reportBody",{...controls,reportId:report.id,closeReport:()=>setReport(null)})));
    }
    function ProjectSurface({api,module,...props}) {
      const snapshot=React.useSyncExternalStore(api.subscribeOverview,api.overview);
      const auth=snapshot?.auth;
      const [username,setUsername]=useState(""),[password,setPassword]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState("");
      useEffect(()=>{
        api.refreshOverview();
        window.addEventListener("focus",api.refreshOverview);
        return ()=>window.removeEventListener("focus",api.refreshOverview);
      },[api,module]);
      async function save(e) {
        e.preventDefault();if(!username.trim()||!password||busy)return;setBusy(true);setError("");
        try{await api.login(username.trim(),password);setPassword("");await api.refreshOverview()}catch(e){setError(e.message)}finally{setBusy(false)}
      }
      if(!snapshot||auth?.configured)return h(NativeProjects,{...props,api,module,key:module+"/"+(auth?.accountId||""),overview:snapshot});
      return h("div",{className:"yw"},h("style",null,styles),h("div",{className:"yw-inner"},h("div",{className:"yw-empty"},
        h("h1",null,"译禾小助手"),
        auth&&h("form",{className:"yw-block",onSubmit:save},h("h2",null,"登录公司账号"),
          field("账号",h("input",{autoComplete:"username",value:username,onChange:e=>setUsername(e.target.value)})),
          field("密码",h("input",{type:"password",autoComplete:"current-password",value:password,onChange:e=>setPassword(e.target.value)})),
          row(h("button",{className:"yw-primary",disabled:busy||!username.trim()||!password,type:"submit"},busy?"正在登录…":"登录"))),
        (error||snapshot.error)&&h("p",{role:"alert",className:"yw-notice"},error||snapshot.error),
        (error||snapshot.error)&&btn("重新检查",()=>{setError("");api.refreshOverview()}))));
    }
    // The native right bar uses this committed chat as its session target while
    // a plugin panel is foreground. General workspace selection stays independent.
    function useProjectSidebar(module,sessionId){
      React.useLayoutEffect(()=>{
        const project={panelId:"yeehe-"+module+"-workbench",sessionId};
        globalThis.__yeeheProjectSidebar=project;
        globalThis.dispatchEvent(new Event("yeehe:project-sidebar"));
        return ()=>{
          if(globalThis.__yeeheProjectSidebar!==project)return;
          delete globalThis.__yeeheProjectSidebar;
          globalThis.dispatchEvent(new Event("yeehe:project-sidebar"));
        };
      },[module,sessionId]);
    }
    function BoundPreviewChat({sessionId,renderFactorySlot,project,api}) {
      useProjectSidebar("translate",sessionId);
      const [guide,setGuide]=useState(null);
      const blank=useBlankProject(api,sessionId);
      const factory=useRef(renderFactorySlot);
      factory.current=renderFactorySlot;
      const views=React.useMemo(()=>function ProjectTranscript({renderSlot}) {
        return h(React.Fragment,null,blank&&h(React.Fragment,null,factory.current("yeehe.mascot.flight",{}),h("h1",{className:"yt-question"},"要翻译哪些文本？")),renderSlot("conversation.session",{view:"chat"}),
          factory.current("yeehe.translation-preview.activity",{}));
      },[sessionId,blank]);
      useEffect(()=>{
        function open(e){if(e.detail?.sessionId===sessionId)setGuide({example:!!e.detail.example})}
        window.addEventListener("yeehe.translation-preview:edit-guide",open);
        return ()=>window.removeEventListener("yeehe.translation-preview:edit-guide",open);
      },[sessionId]);
      return h(React.Fragment,null,h("main",{className:"yt-main","aria-label":"AI 翻译对话"},
        h("header",{className:"yt-crumb"},h("span",null,"AI 翻译"),h("span",{"aria-hidden":true},"/"),h("strong",null,project.name)),
        renderFactorySlot("conversation.content",{variant:"embedded",phase:blank?"hero":"active",hero:false},{slots:{views}})),
        guide&&h("aside",{className:"yt-guide-editor","data-ytp-guide-aside":"","aria-label":"编辑风格指南"},
          renderFactorySlot("yeehe.translation-preview.guide-editor",{example:guide.example,close:()=>setGuide(null)})));
    }
    function useBlankProject(api,id){
      const list=api.sessionList;
      return React.useSyncExternalStore(fn=>list.subscribe(fn),()=>list.getSnapshot().byId[id]?.blank===true);
    }
    function NativeConversation({renderFactorySlot,sessionId,project,api}) {
      useProjectSidebar(project.module,sessionId);
      const blank=useBlankProject(api,sessionId);
      const factory=useRef(renderFactorySlot);
      factory.current=renderFactorySlot;
      const group=project.module==="feishu";
      const groupControls=React.useMemo(()=>group?{project,rpc:features(api,project).rpc}:null,[api,group,project.sessionId]);
      const views=React.useMemo(()=>({renderSlot})=>h(React.Fragment,null,
        blank&&(group?h("p",{className:"yt-group-hint"},"拖入文件可直接发到群里，也可以在这里描述要创建的表格或文档。"):
          h(React.Fragment,null,factory.current("yeehe.mascot.flight",{}),h("h1",{className:"yt-question"},project.module==="review"?"要审校哪些文本？":"要预处理哪些文件？"))),
        // DSH binds the composer draft to this session even while its transcript is empty.
        renderSlot("conversation.session",{view:"chat"}),
        group&&factory.current("yeehe.feishu.activity",groupControls)),[project.module,blank,group,groupControls]);
      return renderFactorySlot("conversation.content",{variant:"embedded",phase:blank?"hero":"active",hero:false},{slots:{views}});
    }
    function registerGroupTemplates(ctx,api){
      const templates=[
        {name:"querysheet",label:"QuerySheet",description:"新建翻译提问表",prompt:"帮我按 QuerySheet 模板新建一张翻译提问表。"},
        {name:"buglist",label:"Buglist",description:"新建本地化缺陷表",prompt:"帮我按 Buglist 模板新建一张本地化缺陷表。"},
      ];
      const prompts=templates.map(row=>row.prompt);
      const inGroup=id=>api.overview()?.projects?.some(p=>p.sessionId===id&&p.module==="feishu")===true;
      for(const row of templates){
        ctx.effect(()=>ctx.commandUi.register({
          name:row.name,label:()=>row.label,description:()=>row.description,icon:icons.IconDataOutlineRegular,
          available:({sessionId})=>inGroup(sessionId),
          ui:{kind:"action",run:({sessionId})=>api.insertGroupPrompt(sessionId,row.prompt,prompts)},
        }),row.label+" 群建表模板");
      }
      // DSH 0.2.2-rc.5 uses the same command source for “+” and typed slash
      // commands. Filter its candidate list before native keyboard/pointer
      // dispatch so both use exactly the visible indices and the real picker.
      // Cordis hands consumers a scoped service facade. The source callback
      // closes over the runtime instance, so adapt its method at the prototype.
      const service=Object.getPrototypeOf(ctx.commandUi);
      const native=service.candidates;
      const own=Object.getOwnPropertyDescriptor(service,"candidates");
      const names=["file",...templates.map(row=>row.name)];
      ctx.effect(()=>{
        async function candidates(session,request){
          const id=session.sessionId;
          const rows=await native.call(this,session,request);
          if(!inGroup(id)||request.query!=="")return rows;
          return names.flatMap(name=>{
            const row=rows.find(item=>item.name===name);
            if(!row)return [];
            return [{...row,section:undefined,...(name==="file"?{label:"上传文件"}:{})}];
          });
        }
        Object.defineProperty(service,"candidates",{configurable:true,writable:true,value:candidates});
        return ()=>{if(service.candidates===candidates){
          if(own)Object.defineProperty(service,"candidates",own);else delete service.candidates;
        }};
      },"精简飞书群加号菜单");
    }
    function ProjectInputOptions(){
      const context=React.useContext(ProjectContext);
      if(!context||context.project.module==="feishu")return null;
      return h(InputOptions,{...context,key:context.project.sessionId});
    }
    const extractionModes={term:"术语",nontrans:"非译元素",both:"术语和非译元素"};
    const optionLabels={extractionMode:"提取内容",reviewIntensity:"审校强度",sourceLanguage:"源语言",targetLanguage:"目标语言",tb:"术语库",tm:"记忆库"};
    const commonLanguages=["简体中文","繁体中文","英语","日语","韩语","法语","德语","西班牙语","葡萄牙语（巴西）","葡萄牙语（葡萄牙）","意大利语","俄语"];
    function ReviewLibraryAccount({rpc,sessionId,onChanged}){
      const [account,setAccount]=useState(null),[user,setUser]=useState(""),[password,setPassword]=useState("");
      const [busy,setBusy]=useState(false),[error,setError]=useState("");
      const call=(op,args={})=>rpc("review",{sessionId,op,...args});
      async function change(op){
        setBusy(true);setError("");
        try{const result=await call(op,op==="projectMemoQLogin"?{username:user.trim(),password}:{});
          setAccount(result);setPassword("");onChanged()}catch(e){setError(e.message)}finally{setBusy(false)}
      }
      useEffect(()=>{let live=true;call("projectMemoQ").then(x=>{if(live)setAccount(x)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[sessionId]);
      return h("details",null,h("summary",null,account?.bound?"项目账号 · "+account.username:"登录项目 memoQ 账号"),
        account?.bound?btn("退出项目账号",()=>change("projectMemoQLogout"),{disabled:busy}):
        h("div",null,field("公司 memoQ 账号",h("input",{value:user,autoComplete:"username",onChange:e=>setUser(e.target.value)})),
          field("密码",h("input",{type:"password",value:password,autoComplete:"current-password",onChange:e=>setPassword(e.target.value),
            onKeyDown:e=>{if(e.key==="Enter"){e.preventDefault();if(!busy&&user.trim()&&password)change("projectMemoQLogin")}}})),
          btn("登录",()=>change("projectMemoQLogin"),{disabled:!user.trim()||!password||busy})),error&&h("p",{role:"alert"},error));
    }
    function LanguageChoice({api,project,field}) {
      const trigger=useRef(null),panel=useRef(null),search=useRef(null);
      const [open,setOpen]=useState(false),[query,setQuery]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState("");
      const [position,setPosition]=useState({});
      const label=optionLabels[field], multiple=project.module!=="preprocess";
      const [pending,setPending]=useState(null);
      const selected=(pending??(project.resources[field]||"auto")).split(/[,，、]/u).map(v=>v.trim()).filter(Boolean);
      const labels={auto:"自动检测",none:"无源文"};
      const catalog=React.useSyncExternalStore(api.subscribeOverview,()=>api.overview()?.languageOptions??commonLanguages);
      const options=[...new Set(["auto",...(field==="sourceLanguage"&&project.module==="review"?["none"]:[]),...commonLanguages,...catalog,...selected])];
      const text=v=>labels[v]||v;
      const visible=options.filter(v=>text(v).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
      React.useLayoutEffect(()=>{
        if(!open)return;
        const el=panel.current,anchor=trigger.current;
        function place(){
          const bounds=anchor.getBoundingClientRect(),width=Math.min(272,innerWidth-16);
          const above=bounds.top-12,below=innerHeight-bounds.bottom-12,up=above>=185||above>=below;
          setPosition({left:Math.max(8,Math.min(bounds.left,innerWidth-width-8)),width,
            top:up?"auto":bounds.bottom+6,bottom:up?innerHeight-bounds.top+6:"auto",maxHeight:Math.max(90,Math.min(322,up?above:below))});
        }
        const close=e=>{if(e.newState==="closed")setOpen(false)};
        place();el.addEventListener("toggle",close);el.showPopover();search.current.focus();
        addEventListener("resize",place);document.addEventListener("scroll",place,true);
        return ()=>{el.removeEventListener("toggle",close);removeEventListener("resize",place);document.removeEventListener("scroll",place,true);if(el.matches(":popover-open"))el.hidePopover()};
      },[open]);
      async function choose(value){
        if(busy)return;
        let next=[value];
        if(multiple&&!["auto","none"].includes(value)){
          next=selected.filter(v=>!["auto","none",value].includes(v));
          if(!selected.includes(value))next.push(value);
          if(!next.length)next=["auto"];
        }
        setPending(next.join(","));setBusy(true);setError("");
        try{
          const updated=await api.action("resources",{module:project.module,sessionId:project.sessionId,resources:{[field]:next.join(",")}});
          api.projectChanged(project.sessionId,updated);
          if(!multiple){setOpen(false);trigger.current.focus()}
        }catch(e){setError(e.message)}finally{setPending(null);setBusy(false)}
      }
      const custom=query.trim(),caption=selected.map(text).join("、");
      return h(React.Fragment,null,btn(label+" · "+caption,()=>{setOpen(v=>!v);setQuery("");setError("")},{
        ref:trigger,className:"yp-action",title:label+" · "+caption,"aria-label":label,"aria-expanded":open,"aria-haspopup":"dialog"}),
        open&&h("div",{ref:panel,popover:"auto",className:"yp-language-pop",style:position,role:"dialog","aria-label":"选择"+label},
          h("input",{ref:search,type:"search",value:query,placeholder:"搜索或输入"+label,maxLength:120,onChange:e=>setQuery(e.target.value),
            onKeyDown:e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing&&custom){e.preventDefault();if(!/[,，、]/u.test(custom))void choose(options.find(v=>text(v)===custom)||custom)}}}),
          h("div",{className:"yp-language-list"},...visible.map(v=>h("label",{key:v},
            h("input",{type:multiple?"checkbox":"radio",checked:selected.includes(v),disabled:busy,onChange:()=>choose(v)}),text(v))),
            custom&&!/[,，、]/u.test(custom)&&!options.some(v=>text(v).toLowerCase()===custom.toLowerCase())&&btn("添加并使用“"+custom+"”",()=>choose(custom),{disabled:busy})),
          error&&h("div",{role:"alert"},error)));
    }
    function InputOptions({api,project}){
      const [field,setField]=useState(""),[draft,setDraft]=useState(""),[custom,setCustom]=useState("");
      const [items,setItems]=useState([]),[query,setQuery]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState("");
      const [limit,setLimit]=useState(60);
      const [catalogRevision,setCatalogRevision]=useState(0);
      const [source,setSource]=useState("memoq"),[remote,setRemote]=useState([]),[catalog,setCatalog]=useState(null),[remoteChanged,setRemoteChanged]=useState(false);
      const dialog=useRef(null),resources=project.resources;
      useEffect(()=>{
        if(!field)return;
        const el=dialog.current;
        el.showModal();
        return ()=>el.close();
      },[field]);
      useEffect(()=>{
        let active=true;
        if(source==="file"&&(field==="tb"||field==="tm")){
          const suffix=field==="tb"?".xlsx":".tmx";
          api.files(project.sessionId,suffix).then(data=>{
            if(active)setItems((data.matches||[]).filter(f=>f.type==="file"&&f.path.toLowerCase().endsWith(suffix)).map(f=>f.path))
          }).catch(e=>{if(active)setError(e.message)});
        }
        return ()=>{active=false};
      },[source,field,api,project.sessionId]);
      useEffect(()=>{
        if(source!=="memoq"||(field!=="tb"&&field!=="tm"))return;
        let active=true;setCatalog(null);setError("");
        api.rpc(project.module,{op:"resourceCatalog",sessionId:project.sessionId,kind:field}).then(list=>{if(active)setCatalog(list)})
          .catch(e=>{if(active){setCatalog([]);setError(e.message)}});
        return ()=>{active=false};
      },[source,field,api,project.module,project.sessionId,catalogRevision]);
      function value(k){return resources[k]||(k==="extractionMode"?"term":k==="reviewIntensity"?"中":"")}
      function open(k){
        setDraft(value(k));setCustom(resources.reviewCustom||"");setQuery("");setItems([]);setError("");
        setRemote(JSON.parse(resources[k==="tb"?"remoteTB":"remoteTM"]||"[]"));setRemoteChanged(false);setLimit(60);setCatalog(null);setSource("memoq");setField(k)
      }
      async function apply(e){
        e.preventDefault();if(busy)return;setBusy(true);setError("");
        try{
          const patch={[field]:draft.trim()};
          if(remoteChanged)patch[field==="tb"?"remoteTB":"remoteTM"]=JSON.stringify(remote);
          if(field==="reviewIntensity"&&draft==="自定义")patch.reviewCustom=custom.trim();
          const updated=await api.action("resources",{module:project.module,sessionId:project.sessionId,resources:patch});
          api.projectChanged(project.sessionId,updated);setField("")
        }catch(e){setError(e.message)}finally{setBusy(false)}
      }
      const library=field==="tb"||field==="tm";
      const choices=field==="extractionMode"?Object.entries(extractionModes):field==="reviewIntensity"?
        [["轻","轻 · 仅看低错"],["中","中 · 检查语义偏差"],["高","高 · 包含表达优化"],["自定义","自定义"]]:null;
      const keys=project.module==="translate"?["sourceLanguage","targetLanguage"]:project.module==="review"?["reviewIntensity","sourceLanguage","targetLanguage","tb","tm"]:["extractionMode","sourceLanguage","tb"];
      const localAllowed=project.module==="review";
      function optionCaption(k){
        if(k==="extractionMode")return extractionModes[value(k)];
        if(k==="tb"||k==="tm"){
          const selected=JSON.parse(resources[k==="tb"?"remoteTB":"remoteTM"]||"[]");
          const names=[...(value(k)?[value(k).split(/[\\/]/).pop()]:[]),...selected.map(r=>r.name)];
          return names.length===1?names[0]:names.length?names.length+" 个":"";
        }
        return value(k);
      }
      const selectedIds=new Set(remote.map(r=>r.id));
      const results=library?[...remote,...(catalog||[]).filter(r=>!selectedIds.has(r.id))].filter(r=>[r.name,r.project,...(r.languages||[])].join(" ").toLowerCase().includes(query.trim().toLowerCase())):[];
      return h(React.Fragment,null,...keys.map(k=>k==="sourceLanguage"||k==="targetLanguage"?h(LanguageChoice,{api,project,field:k,key:k}):btn([optionLabels[k],optionCaption(k)].filter(Boolean).join(" · "),()=>open(k),{key:k,title:optionLabels[k],className:"yp-action"})),
        field&&h("dialog",{ref:dialog,className:library?"yp-options yp-library-picker":"yp-options",onCancel:e=>{e.preventDefault();if(!busy)setField("")},"aria-label":optionLabels[field]},
          h("form",{onSubmit:apply},h("strong",null,optionLabels[field]),
            choices?h("select",{value:draft,onChange:e=>setDraft(e.target.value)},...choices.map(([v,label])=>h("option",{key:v,value:v},label))):
              library?h("div",{className:"yp-library-body"},localAllowed&&h("select",{"aria-label":"资源来源",value:source,onChange:e=>{setSource(e.target.value);setError("");setQuery("")}},h("option",{value:"memoq"},"memoQ"),h("option",{value:"file"},"本地文件")),
                localAllowed&&source==="memoq"&&h(ReviewLibraryAccount,{rpc:api.rpc,sessionId:project.sessionId,onChanged:()=>setCatalogRevision(n=>n+1)}),
                h("input",{type:"search",value:query,onChange:e=>{setQuery(e.target.value);setLimit(60)},placeholder:source==="file"?"搜索工作区文件":"按库名、项目或语言搜索"}),
                source==="memoq"?h("div",{className:"yp-library-results"},catalog===null?"正在读取…":null,
                  ...results.slice(0,limit).map(r=>
                    h("label",{key:r.id,style:{display:"flex",gap:7,paddingBlock:3}},h("input",{type:"checkbox",style:{width:"auto"},checked:remote.some(v=>v.id===r.id),onChange:e=>{
                      setRemote(e.target.checked?[...remote,{id:r.id,name:r.name}]:remote.filter(v=>v.id!==r.id));setRemoteChanged(true)
                    }}),r.name)),catalog!==null&&!error&&results.length===0&&h("small",null,query?"未找到匹配的资源库":"暂无可选择的资源库"),
                  results.length>limit&&btn("显示更多",()=>setLimit(v=>v+60),{type:"button"})):h(React.Fragment,null,
                h("select",{size:5,value:draft,onChange:e=>setDraft(e.target.value)},h("option",{value:""},"不使用"),...Array.from(new Set([draft,...items])).filter(p=>p&&p.toLowerCase().includes(query.toLowerCase())).map(p=>h("option",{value:p,key:p},p))),
                h("input",{value:draft,onChange:e=>setDraft(e.target.value),placeholder:field==="tm"?"工作区 TMX 文件":"术语表路径或已导入的术语库 ID"}))):
                null,
            field==="reviewIntensity"&&draft==="自定义"&&h("textarea",{placeholder:"输入本项目的审校要求",value:custom,maxLength:2000,onChange:e=>setCustom(e.target.value)}),
            error&&h("p",{role:"alert"},error),h("footer",null,btn("取消",()=>setField(""),{disabled:busy}),
              h("button",{type:"submit",disabled:busy||(field==="reviewIntensity"&&draft==="自定义"&&!custom.trim())},"应用")))));
    }
    function NativeProjects({api,module,overview,nativeChat,renderSlot,renderFactorySlot}) {
      const projects=overview?.projects.filter(p=>p.module===module)||[];
      const groups=module==="feishu";
      const reviewChildren=new Map();
      if(module==="review")for(const p of projects){
        if(p.reviewOwnerId===p.sessionId)continue;
        if(!reviewChildren.has(p.reviewOwnerId))reviewChildren.set(p.reviewOwnerId,[]);
        reviewChildren.get(p.reviewOwnerId).push(p);
      }
      const railProjects=module==="review"?projects.filter(p=>p.sessionId===p.reviewOwnerId)
        .flatMap(p=>[p,...(reviewChildren.get(p.sessionId)||[])]):projects;
      const [membership,setMembership]=useState([]),[accountRevision,setAccountRevision]=useState(0);
      const [selected,setSelected]=useState(()=>readSelected(module));
      const [busy,setBusy]=useState(false),[error,setError]=useState(""),[tools,setTools]=useState(false);
      const [session,setSession]=useState(null),[retry,setRetry]=useState(0),[failedId,setFailedId]=useState(null);
      const project=groups?projects.find(p=>p.sessionId===selected&&membership.includes(p.groupId)):
        projects.find(p=>p.sessionId===selected)||projects[0],id=project?.sessionId;
      useEffect(()=>{
        if(!groups)return;
        function accountChanged(){setMembership([]);setSelected("");choose(module,"");setAccountRevision(n=>n+1)}
        window.addEventListener("yeehe:memoq-account-changed",accountChanged);
        return ()=>window.removeEventListener("yeehe:memoq-account-changed",accountChanged);
      },[groups,module]);
      const [report,setReport]=useState(null),[reviewPane,setReviewPane]=useState("");
      const [reportWidth,setReportWidth]=useState(null);
      const shellRef=useRef(null),dragRef=useRef(null);
      function resizeReport(width){
        const shell=shellRef.current;
        if(!shell)return;
        const rail=shell.querySelector('.yt-projects');
        const available=shell.getBoundingClientRect().width-(rail?.getBoundingClientRect().width||0)-8;
        setReportWidth(Math.max(240,Math.min(width,Math.max(240,available-280))));
      }
      const openPane=useRef("");
      openPane.current=reviewPane;
      const openReport=React.useCallback((task,automatic=false)=>{
        if(automatic&&openPane.current)return;
        setReviewPane("");setReport({id:task.id,owner:id})
      },[id]);
      function toggleReviewPane(pane){setReport(null);setReviewPane(current=>current===pane?"":pane)}
      useEffect(()=>{
        if(!id)return;
        let active=true;
        async function open(){
          try{
            const entry=api.projectSession(module,id);
            await entry.promise;
            if(active){setSession(entry);setFailedId(null)}
          }catch(e){
            if(active){setFailedId(id);setError(/unknown session/i.test(e.message)?"DSH 找不到关联的会话。":e.message)}
          }
        }
        open();
        return ()=>{active=false};
      },[api,module,id,retry]);
      const activeSession=api.cachedSession(module,id)||(id&&session?.id===id?session:null);
      function select(next){choose(module,next);setSelected(next);setTools(false);setReviewPane("");setError("");setFailedId(null);if(next===id&&failedId===id)setRetry(n=>n+1)}
      async function selectGroup(group){
        if(busy)return;
        const existing=projects.find(p=>p.groupId===group.id);
        if(existing){select(existing.sessionId);return}
        setBusy(true);setError("");
        try{
          const p=await api.create(module,group.name,group.id);
          if(p){api.projectChanged(p.sessionId,p);select(p.sessionId)}
        }catch(e){setError(e.message)}finally{setBusy(false)}
      }
      async function create(folder,parent){
        if(busy)return;
        setBusy(true);setError("");
        try{
          const next=await api.create(module,"",undefined,folder,parent);
          if(next){api.projectChanged(next.sessionId,next);select(next.sessionId)}
        }catch(e){setError(e.message)}finally{setBusy(false)}
      }
      return h("div",{className:"yt-shell",ref:shellRef},h("style",null,previewStyles),
        h("nav",{className:"yt-projects","aria-label":groups?"群会话":modules[module].name+"项目"},
          h("div",{className:"yt-railhead"},h("h2",null,groups?"群聊":"项目会话"),!groups&&btn("+",()=>create(),{"aria-label":"选择项目文件夹",title:"选择项目文件夹",disabled:busy||!overview})),
          groups&&overview&&h(React.Fragment,{key:accountRevision},renderSlot("yeehe.workbench.groups",{...features(api,project),project,selectGroup,onMembership:setMembership,disabled:busy},{only:"feishu"})),
          ...(groups?[]:railProjects).map(p=>btn(h(React.Fragment,null,h(icons.IconDataOutlineRegular,{size:15}),h("span",null,p.name)),
            ()=>select(p.sessionId),{key:p.sessionId,className:"yt-project",title:p.cwd,
              style:module==="review"&&p.reviewOwnerId!==p.sessionId?{paddingInlineStart:27}:undefined,"aria-current":id===p.sessionId?"page":undefined}))),
        h(module==="translate"&&project?"div":"main",{className:"yt-main","aria-label":module==="translate"&&project?undefined:modules[module].name+"对话"},
          (module!=="translate"||!project)&&h("header",{className:module==="review"?"yt-crumb yt-review-head":"yt-crumb"},modules[module].name,project&&h(React.Fragment,null,"/",
            h("strong",null,module==="review"&&project.reviewOwnerId!==id?project.reviewProjectName+" / "+project.name:project.name),
            module==="review"?h("div",null,
              btn("在此项目新建对话",()=>create(project.cwd,project),{disabled:busy}),
              btn("审校规范",()=>toggleReviewPane("rules"),{"aria-expanded":reviewPane==="rules"}),
              btn("历次审校",()=>toggleReviewPane("tasks"),{"aria-expanded":reviewPane==="tasks"}),
              btn("⋯",()=>toggleReviewPane("project"),{"aria-label":"管理当前审校项目","aria-expanded":reviewPane==="project"})):
              module==="preprocess"&&btn(tools?"返回对话":"预处理工具",()=>setTools(v=>!v),{"aria-expanded":tools,style:{marginInlineStart:"auto"}}))),
          error&&h("div",{role:"alert"},failedId===id&&project?"项目对话未能打开。"+error:error,failedId===id&&project&&btn("重试",()=>{setError("");setRetry(n=>n+1)}),
            !groups&&module!=="review"&&failedId===id&&project&&btn("在此文件夹新建对话",()=>create(project.cwd),{disabled:busy})),
          !project&&overview&&h("div",{style:{margin:"auto",textAlign:"center"}},groups?"选择群聊后即可发送文件或提出要求。":h(React.Fragment,null,h("h2",null,"选择"+modules[module].name+"项目"),btn("选择项目文件夹",()=>create(),{disabled:busy}))),
          project&&activeSession&&h("div",{style:{display:tools?"none":"flex",flex:"1 1 0",minHeight:0,flexDirection:module==="translate"?"row":"column"}},
            module==="review"&&reviewPane!=="rules"&&report?.owner!==id&&renderSlot("yeehe.workbench.tool",features(api,project,{view:"learning"}),{only:"review"}),
            h(ProjectContext.Provider,{value:{api,project,openReport}},nativeChat(activeSession.ref,id,project))),
          tools&&project&&h("div",{className:"yw",style:{overflow:"auto"}},h("style",null,styles),h(ProjectTools,{key:id,api,project,renderSlot,renderFactorySlot,
            onChange:p=>api.projectChanged(id,p),onRemove:()=>{api.projectChanged(id,null);select("")}}))),
        reviewPane&&module==="review"&&project&&h("aside",{className:"yt-guide-editor","aria-label":({rules:"审校规范",tasks:"历次审校",project:"管理审校项目"})[reviewPane]},
          h("header",{className:"yt-crumb"},h("strong",null,({rules:"审校规范",tasks:"历次审校",project:"管理审校项目"})[reviewPane]),
            btn("关闭",()=>setReviewPane(""),{"aria-label":"关闭侧栏",style:{marginInlineStart:"auto"}})),
          reviewPane==="project"?h("div",{className:"yw",style:{paddingInline:14}},h("style",null,styles),
            h(ProjectActions,{key:id,api,project,update:p=>api.projectChanged(id,p),onRemove:()=>{api.projectChanged(id,null);select("")}})):
            renderSlot("yeehe.workbench.tool",features(api,project,{view:reviewPane,openReport}),{only:"review"})),
        report&&report.owner===id&&project&&!tools&&h("div",{className:"yt-report-resizer",role:"separator",tabIndex:0,"aria-label":"调整报告宽度","aria-orientation":"vertical",
          onPointerDown:e=>{if(e.button!==0)return;const aside=e.currentTarget.nextElementSibling;dragRef.current={x:e.clientX,width:aside.getBoundingClientRect().width};e.currentTarget.setPointerCapture(e.pointerId)},
          onPointerMove:e=>{if(dragRef.current)resizeReport(dragRef.current.width+dragRef.current.x-e.clientX)},
          onPointerUp:e=>{dragRef.current=null;e.currentTarget.releasePointerCapture(e.pointerId)},onPointerCancel:()=>{dragRef.current=null},
          onKeyDown:e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();resizeReport((reportWidth??e.currentTarget.nextElementSibling.getBoundingClientRect().width)+(e.key==='ArrowLeft'?20:-20))}}}),
        report&&report.owner===id&&project&&!tools&&h("aside",{className:"yt-guide-editor","aria-label":"结果报告",style:reportWidth===null?undefined:{flexBasis:reportWidth,maxWidth:'calc(100% - 280px)'}},
          h("header",{className:"yt-crumb"},h("strong",null,"结果报告"),btn("关闭",()=>setReport(null),{"aria-label":"关闭报告",style:{marginInlineStart:"auto"}})),
          renderFactorySlot("yeehe.workbench.reportBody",features(api,project,{reportId:report.id,closeReport:()=>setReport(null),
            sendAgent:async text=>{await api.send(id,text,false);setReport(null)}}))));
    }
    function TranslationShell({api,initial,SessionProvider,renderSlot}) {
      useEffect(()=>{if(!api.overview()?.languageOptions)api.refreshOverview()},[api]);
      const [projects,setProjects]=useState(initial.projects),[id,setId]=useState(initial.id);
      const [ref,setRef]=useState(null),[creating,setCreating]=useState(false),[newName,setNewName]=useState("");
      const [error,setError]=useState(""),[busy,setBusy]=useState(false);
      const project=projects.find(p=>p.sessionId===id);
      useEffect(()=>{
        let alive=true;
        const reference=api.retainPreview(id);
        reference.ready.then(()=>{if(alive)setRef({id,reference})}).catch(e=>{if(alive)setError(e.message)});
        return ()=>{alive=false;reference.release()};
      },[api,id]);
      function select(next){choose("translate",next);setId(next);setError("");setCreating(false);setNewName("")}
      async function create(e){
        e.preventDefault();if(busy||!newName.trim())return;
        setBusy(true);setError("");
        try{const next=await api.createPreview(newName.trim());setProjects(next.projects);select(next.id)}
        catch(e){setError(e.message)}finally{setBusy(false)}
      }
      return h("div",{className:"yt-shell"},h("style",null,previewStyles),
        h("nav",{className:"yt-projects","aria-label":"翻译项目","data-ytp-projects":""},
          h("div",{className:"yt-railhead"},h("h2",null,"项目会话"),btn("+",()=>setCreating(!creating),{"aria-label":"新建翻译项目","aria-expanded":creating})),
          creating&&h("form",{className:"yt-create",onSubmit:create},
            h("input",{autoFocus:true,"aria-label":"新项目名称",placeholder:"项目名称",value:newName,maxLength:65,onChange:e=>setNewName(e.target.value)}),
            btn("创建项目",undefined,{type:"submit",disabled:busy||!newName.trim()})),
          ...projects.map(p=>btn(h(React.Fragment,null,h(icons.IconDataOutlineRegular,{size:15,"aria-hidden":true}),h("span",null,p.name)),
            ()=>select(p.sessionId),{key:p.sessionId,className:"yt-project","aria-current":p.sessionId===id?"page":undefined,title:p.name}))),
        error&&h("p",{className:"yt-alert",role:"alert"},error),
        ref?.id===id&&project?h(SessionProvider,{session:ref.reference,key:id},
          h(ProjectContext.Provider,{value:{api:{...api,projectChanged:(sid,p)=>{api.projectChanged(sid,p);setProjects(old=>old.map(item=>item.sessionId===sid?p:item))}},project}},renderSlot("yeehe.translation-preview.chat",{project}))):h("main",{className:"yt-main","aria-busy":"true"}));
    }
    function TranslationEntry({api,children,SessionProvider,renderSlot}) {
      const [ordinary,setOrdinary]=useState(()=>api.previewModeKnown()===false),[initial,setInitial]=useState(null),[error,setError]=useState(""),[retry,setRetry]=useState(0);
      useEffect(()=>{
        if(ordinary)return;
        let active=true;
        api.resolveTranslationPreview().then(info=>{
          if(!active)return;
          if(info)setInitial(info);else setOrdinary(true);
        })
          .catch(e=>{if(active)setError(e.message)});
        return()=>{active=false};
      },[api,retry,ordinary]);
      if(ordinary)return children;
      if(initial)return h(TranslationShell,{api,initial,SessionProvider,renderSlot});
      if(!error)return null;
      return h("div",{className:"yw"},h("style",null,styles),h("div",{className:"yw-inner",role:"alert"},
        note(error),btn("重新打开",()=>{setError("");setRetry(n=>n+1)})));
    }
    function ReportRenderer(props) {
      const {project,renderSlot,...rest}=props;
      return renderSlot("yeehe.workbench.report",{...rest,project},{only:project.module,fallback:note("此任务没有可显示的报告。")});
    }
    function ChatHeader({api,sessionId}) {
      const context=React.useContext(ProjectContext);
      const embedded=context?.project.sessionId===sessionId;
      const openReport=embedded?context.openReport:undefined;
      const [project,setProject]=useState(null),[report,setReport]=useState(null);
      const seen=useRef(null);
      useEffect(()=>{let active=true,timer;
        async function check(){
          try{
            const p=await api.action("get",{sessionId});if(!active)return;
            if(p?.module==="translate"&&await api.isTranslationPreview())return;
            if(!active)return;
            setProject(p);
            if(!p){setReport(null);return}
            const tasks=await api.action("tasks",{sessionId,module:p.module});if(!active)return;
            const first=tasks.find(t=>t.report);setReport(first||null);
            if(first&&seen.current!==null&&first.id!==seen.current){if(openReport)openReport(first,true);else api.nativeReport(sessionId,first)}
            seen.current=first?.id||"";
          }catch{}if(active)timer=setTimeout(check,5000)
        }
        seen.current=null;check();return()=>{active=false;clearTimeout(timer)};
      },[sessionId,openReport]);
      if(!project||embedded&&!report)return null;
      return h("span",{style:{display:"inline-flex",gap:"6px"}},!embedded&&btn("项目工作台",()=>api.home(project)), report&&btn("查看报告",()=>openReport?openReport(report):api.nativeReport(sessionId,report),{className:"yp-action"}));
    }
    function NativeReport({api,sessionId,useTabInfo,renderFactorySlot}) {
      const {tab}=useTabInfo(),[project,setProject]=useState(null),[report,setReport]=useState(null),[error,setError]=useState("");
      const params=tab.navigation?.params;
      const owner=params?.sessionId||sessionId;
      useEffect(()=>{let active=true;(async()=>{
        setProject(null);setReport(null);setError("");
        const p=await api.action("get",{sessionId:owner});if(!p)throw Error("此会话没有绑定项目。");
        const rows=await api.action("tasks",{module:p.module,sessionId:owner});
        const r=params?.id?rows.find(t=>t.id===params.id&&t.report):rows.find(t=>t.report);
        if(!r)throw Error("未找到此项目的报告。");if(active){setProject(p);setReport(r)}
      })().catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[owner,params?.id]);
      return h("div",{className:"yw",style:{overflow:"auto",padding:16}},h("style",null,styles),error?note(error):
        project&&report?renderFactorySlot("yeehe.workbench.reportBody",features(api,project,{reportId:report.id,closeReport:()=>tab.actions.close()})):note("正在读取报告…"));
    }
    const executionMenuCss=`
      .ye-model-cell,.ye-model-choice{box-sizing:border-box;display:flex;align-items:center;gap:6px;width:100%;min-width:0;height:34px;padding:0 8px;border:0;border-radius:var(--dsw-radius-md);outline:0;background:transparent;color:var(--dsw-alias-label-primary);font:inherit;font-size:13px;line-height:20px;text-align:start;cursor:pointer}
      .ye-model-cell:hover:enabled,.ye-model-choice:hover:enabled,.ye-model-cell:focus-visible,.ye-model-choice:focus-visible{background:var(--dsw-alias-interactive-bg-hover)}
      .ye-model-cell{white-space:nowrap}
      .ye-model-cell:disabled{color:var(--dsw-alias-label-dimmed);cursor:default}
      .ye-model-value,.ye-model-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0;flex:1}
      .ye-model-value{text-align:end;color:var(--dsw-alias-label-tertiary)}
      .ye-model-cell svg{flex:none;width:12px;height:12px;color:var(--dsw-alias-menu-icon)}
      [role=menu]:has(> .ye-model-pane){background:var(--dsw-alias-bg-layer-2,Canvas);backdrop-filter:none}
      [role=menu]:has(> .ye-model-pane)>:not(.ye-model-pane){display:none!important}
      .ye-model-pane{display:flex;flex-direction:column;min-height:0;overflow:hidden}
      .ye-model-list{overflow:auto;min-height:0}
      .ye-model-choice{padding:5px 7px;line-height:18px}
      .ye-model-choice svg{flex:none;width:14px;height:14px}
      .ye-model-search{margin:2px 0 3px;min-height:32px}
      .ye-model-search input{font-size:12px}
      .ye-model-empty{padding:8px;color:var(--dsw-alias-label-tertiary);font-size:12px}
    `;
    const managedNames={"gemini-3.8-flash":"Gemini 3.8 Flash","gemini-4-hydrogen":"Gemini 4 Hydrogen","gpt-6.1-terra":"GPT 6.1 Terra","gpt-6.2-sol":"GPT 6.2 Sol","claude-sonnet-5-5":"Claude Sonnet 5.5"};
    function ExecutionModelOption({api,sessionId,directory,locked,dismiss,reportFailure}){
      const overview=React.useSyncExternalStore(api.subscribeOverview,api.overview);
      const {groups:nativeGroups,status,error}=React.useSyncExternalStore(directory.store.subscribe,directory.store.getSnapshot);
      const project=overview?.projects?.find(p=>p.sessionId===sessionId);
      const [pane,setPane]=useState(null),[query,setQuery]=useState(""),[saving,setSaving]=useState(false);
      const [managed,setManaged]=useState(null),[reload,setReload]=useState(0);
      useEffect(()=>{
        if(pane!=="model"||!["translate","review"].includes(project?.module))return;
        let active=true, pending=false;
        async function refresh(){
          if(!active||pending||document.hidden)return;
          pending=true;
          try{
            const ids=await api.action("managedModels",{sessionId,module:project.module});
            if(active)setManaged({sessionId,ids});
          }catch(e){if(active)setManaged({sessionId,ids:[],error:e.message})}
          finally{pending=false}
        }
        void refresh();
        const timer=setInterval(refresh,5000);
        document.addEventListener("visibilitychange",refresh);
        return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",refresh)};
      },[pane,sessionId,project?.module,api,reload]);
      const remote=managed?.sessionId===sessionId?managed:null;
      const groups=remote?.ids.length?[{id:"yeehe-managed",name:"公司提供",models:remote.ids.map(id=>({id,name:managedNames[id]||id}))},...nativeGroups]:nativeGroups;
      const opener=useRef(null),list=useRef(null),alive=useRef(true),savingRef=useRef(false);
      useEffect(()=>{alive.current=true;return()=>{alive.current=false}},[]);
      useEffect(()=>{if(!overview)void api.refreshOverview()},[api,overview]);
      React.useLayoutEffect(()=>{
        if(pane){
          const panel=list.current;
          (panel.querySelector("input")||panel.querySelector('[aria-checked=true]')||panel.querySelector("button"))?.focus();
        }else if(opener.current){
          opener.current.focus();opener.current=null;
        }
      },[pane]);
      if(!project||!["translate","review"].includes(project.module))return null;
      const prefix=project.module==="translate"?"翻译":"审校",selection=project.resources?.executionModel;
      const model=groups.find(g=>g.id===selection?.provider)?.models.find(m=>m.id===selection.model);
      const reasoning=model?.reasoning,effective=selection?.reasoningEffort??reasoning?.defaultEffort;
      const effortText=reasoning?.efforts.find(level=>level.id===effective)?.name||effective||"模型默认";
      const modelText=model?.name||(selection?(selection.provider==="yeehe-managed"?managedNames[selection.model]||selection.model:selection.model)+((selection.provider==="yeehe-managed"?remote&&!remote.error:status==="ready")?"（不可用）":""):"跟随对话模型");
      function drill(event,kind){
        opener.current=event.currentTarget;setQuery("");setPane(kind);
      }
      function cell(kind,label,value){
        return h("button",{type:"button",role:"menuitem",className:"ye-model-cell","aria-label":label,
          "aria-haspopup":"menu","aria-description":value,title:value,disabled:locked||saving,onClick:e=>drill(e,kind)},
          label,h("span",{className:"ye-model-value"},value),h(icons.IconChevronRightOutlineRegular,{"aria-hidden":true}));
      }
      async function select(next){
        if(locked||savingRef.current)return;
        savingRef.current=true;setSaving(true);
        try{
          const updated=await api.action("setExecutionModel",{sessionId,module:project.module,selection:next});
          api.projectChanged(sessionId,updated);
          if(alive.current)dismiss();
        }catch(e){if(alive.current)reportFailure(e.message)}
        finally{savingRef.current=false;if(alive.current)setSaving(false)}
      }
      function choice(key,label,checked,next){
        return h("button",{key,type:"button",role:"menuitemradio","aria-checked":checked,"aria-disabled":locked||saving,title:label,className:"ye-model-choice",
          onClick:()=>{if(locked||savingRef.current)return;if(checked)dismiss();else void select(next)}},h("span",{className:"ye-model-name"},label),
          checked&&h(icons.IconCheckOutlineRegular,{"aria-hidden":true}));
      }
      function paneKey(e){
        if(e.nativeEvent.isComposing)return;
        const items=[...list.current.querySelectorAll('button[role="menuitemradio"]')];
        const index=items.indexOf(document.activeElement);
        if(e.key==="Escape"||e.key==="ArrowLeft"&&e.target.tagName!=="INPUT"||e.key==="Tab"&&e.shiftKey)setPane(null);
        else if(e.key==="ArrowUp"||e.key==="ArrowDown"){
          const forward=e.key==="ArrowDown";
          if(items.length)items[index<0?(forward?0:items.length-1):(index+(forward?1:-1)+items.length)%items.length].focus();
        }else if(e.key==="Tab"||e.key==="Enter"&&e.target.tagName==="INPUT"){
          if(e.target.tagName==="BUTTON")e.target.click();
          else (items.find(item=>item.getAttribute("aria-checked")==="true")||items[0])?.click();
        }else return;
        e.preventDefault();e.stopPropagation();
      }
      const menu=opener.current?.closest('[role=menu]'),needle=query.trim().toLocaleLowerCase();
      const matches=(...terms)=>terms.some(term=>term?.toLocaleLowerCase().includes(needle));
      const resultGroups=pane!=="model"?[]:groups.map(g=>({...g,models:g.models.filter(m=>matches(g.name,m.name,m.id))})).filter(g=>g.models.length);
      const follow=matches("跟随对话模型"),searchable=groups.reduce((count,g)=>count+g.models.length,0)>4;
      return h(React.Fragment,null,h("style",null,executionMenuCss),cell("model",prefix+"模型",modelText),
        !!reasoning?.efforts.length&&cell("effort",prefix+"推理等级",effortText),
        pane&&menu&&require("react-dom").createPortal(h("div",{ref:list,className:"ye-model-pane",onKeyDown:paneKey,
          role:"group","aria-label":prefix+(pane==="model"?"模型":"推理等级"),"aria-busy":saving},
          h("button",{type:"button",role:"menuitem",className:"ye-model-cell","aria-label":"返回",onClick:()=>setPane(null)},
            h(icons.IconChevronLeftOutlineRegular,{"aria-hidden":true}),prefix+(pane==="model"?"模型":"推理等级")),
          pane==="model"&&searchable&&h(icons.Input,{className:"ye-model-search",role:"searchbox","aria-label":"搜索模型",
            placeholder:"搜索模型",value:query,onChange:e=>setQuery(e.target.value)}),
          h("div",{className:"ye-model-list scrollable"},pane==="model"?h(React.Fragment,null,
            follow&&choice("follow","跟随对话模型",!selection,null),
            !remote&&h("div",{className:"ye-model-empty",role:"status"},"正在读取公司模型…"),
            remote?.error&&h("div",{className:"ye-model-empty",role:"status"},"公司模型："+remote.error),
            remote?.error&&h("button",{type:"button",className:"ye-model-choice",onClick:()=>setReload(n=>n+1)},"重新读取公司模型"),
            remote&&!remote.error&&!remote.ids.length&&h("div",{className:"ye-model-empty",role:"status"},"公司暂未开放"+prefix+"模型"),
            ...resultGroups.map(g=>h(icons.MenuGroup,{key:g.id,label:g.name||g.id},
              g.models.map(m=>choice(m.id,m.name||m.id,g.id===selection?.provider&&m.id===selection?.model,{provider:g.id,model:m.id})))),
            status==="error"&&h("button",{type:"button",className:"ye-model-choice",title:error,onClick:()=>directory.load().catch(e=>reportFailure(e.message))},"重新读取模型"),
            !follow&&!resultGroups.length&&h("div",{className:"ye-model-empty",role:"status"},"未找到匹配的模型")):
            reasoning&&h(React.Fragment,null,choice("default","模型默认",selection.reasoningEffort===undefined,{provider:selection.provider,model:selection.model}),
              ...reasoning.efforts.map(level=>choice(level.id,level.name,selection.reasoningEffort===level.id,{...selection,reasoningEffort:level.id}))))),menu));
    }
    // The native workspace tree, search and picker must see the same catalogue.
    // DSH keeps all sessions in its host list, including those retained by plugins.
    function generalNavigation(overview,sessions,workspaces) {
      const owned=new Set(overview?.projectSessionIds??overview?.projects?.map(p=>p.sessionId));
      const byId={...sessions.byId},projections={...sessions.projectionsBySession};
      const children=new Map();
      for(const s of Object.values(byId)){
        if(!s.parentId)continue;
        if(!children.has(s.parentId))children.set(s.parentId,[]);
        children.get(s.parentId).push(s.id);
      }
      for(const id of owned){
        for(const child of children.get(id)||[])owned.add(child);
        delete byId[id];delete projections[id];
      }
      const items=workspaces.items.flatMap(w=>{
        const sessionIds=w.sessionIds.filter(id=>!owned.has(id));
        if(w.sessionIds.length&&!sessionIds.length)return [];
        return [sessionIds.length===w.sessionIds.length?w:{...w,sessionIds}];
      });
      return {sessions:{...sessions,ids:sessions.ids.filter(id=>!owned.has(id)),byId,projectionsBySession:projections},
        workspaces:{...workspaces,items,archivedSessionIds:workspaces.archivedSessionIds.filter(id=>!owned.has(id)),
          pinnedSessionIds:workspaces.pinnedSessionIds.filter(id=>!owned.has(id))}};
    }
    function installGeneralNavigation(ctx,api) {
      let lastScope,lastSessions,lastWorkspaces,projection;
      function read(){
        const scope=api.overview(),sessions=ctx.sessions.list.getSnapshot(),workspaces=ctx.workspaces.list.getSnapshot();
        if(scope!==lastScope||sessions!==lastSessions||workspaces!==lastWorkspaces||!projection){
          projection=generalNavigation(scope,sessions,workspaces);
          lastScope=scope;lastSessions=sessions;lastWorkspaces=workspaces;
        }
        return projection;
      }
      function subscribe(listener){
        const stop=[api.subscribeOverview(listener),ctx.sessions.list.subscribe(listener),ctx.workspaces.list.subscribe(listener)];
        return ()=>stop.forEach(fn=>fn());
      }
      // DSH 0.2.2-rc.5 gives the workspace UI standard snapshot hooks and has
      // no per-row filter. Adapt only these two native surfaces, retaining their
      // own registered children, localization, keyboard handling and actions.
      const undo=[];
      for(const slot of ["sidebar.workspaces","conversation.hero.workspace"]){
        const wrapped=new Map();
        function adapt(){
          for(const entry of ctx.slots.entries(slot)){
            if(wrapped.has(entry)||entry.locale!=="workspace")continue;
            const native=entry.component;
            function GeneralSurface(props){
              const view=React.useSyncExternalStore(subscribe,read);
              const scoped=React.useMemo(()=>({
                useSessions:select=>select(view.sessions),useWorkspaces:select=>select(view.workspaces),
              }),[view]);
              return h(native,{...props,...scoped});
            }
            entry.component=GeneralSurface;
            wrapped.set(entry,{native,wrapper:GeneralSurface});
          }
        }
        undo.push(ctx.slots.subscribe(slot,adapt));
        adapt();
        undo.push(()=>{for(const [entry,{native,wrapper}] of wrapped)if(entry.component===wrapper)entry.component=native});
      }
      // Native "New chat" chooses the most recent workspace when none is given.
      // A group from an older installation can still be first in its raw list.
      const nav=ctx.uiWorkspace,original=nav.startSession,descriptor=Object.getOwnPropertyDescriptor(nav,"startSession");
      Object.defineProperty(nav,"startSession",{configurable:true,writable:true,value:function(workspaceId,options){
        if(workspaceId)return original.call(this,workspaceId,options);
        const target=()=>{
          const {sessions,workspaces}=read();
          if(workspaces.items.length===ctx.workspaces.list.getSnapshot().items.length)
            return original.call(this,undefined,options);
          const main=Object.values(sessions.byId).find(s=>s.retainedBy.mainView)?.id;
          const current=workspaces.items.find(w=>w.sessionIds.includes(main));
          const last=w=>w.sessionIds.reduce((time,id)=>Math.max(time,sessions.byId[id]?.updatedAt??-Infinity),-Infinity);
          const recent=workspaces.items.reduce((best,w)=>{
            const time=last(w),rank=Number.isFinite(time)?time:Date.parse(w.createdAt);
            return !best||rank>best.rank?{id:w.workspaceId,rank}:best;
          },null);
          if(current||recent)return original.call(this,current?.workspaceId??recent.id,options);
          return ctx.workspaces.initializeDefault().then(w=>{if(w)original.call(this,w.workspaceId,options)});
        };
        if(api.overview())return target();
        void api.refreshOverview().then(target);
      }});
      undo.push(()=>{if(descriptor)Object.defineProperty(nav,"startSession",descriptor);else delete nav.startSession});
      return ()=>undo.reverse().forEach(fn=>fn());
    }
    function installUpdateSettings(ctx) {
      const updates=globalThis.dshDesktop?.updates;
      if(!updates?.yeeheVersion)return;
      // The native version row embeds the DSH SDK version at compile time.
      // Use the assistant version supplied by its desktop preload.
      const replacements=new Map();
      function VersionRow(){
        const [error,setError]=useState("");
        return h("div",{style:{display:"flex",alignItems:"center",justifyContent:"space-between",gap:16,padding:"16px 0"}},
          h("div",null,h("div",null,"译禾小助手更新"),h("small",{style:{color:"var(--dsw-alias-label-secondary)"}}, "当前版本 "+updates.yeeheVersion),
            error&&h("div",{role:"alert"},error)),
          h("button",{type:"button",onClick:()=>{setError("");updates.open().catch(()=>setError("暂时无法检查更新，请稍后重试。"))},
            style:{font:"inherit",fontSize:13,padding:"7px 12px",borderRadius:8,cursor:"pointer",color:"inherit",
              background:"var(--dsw-alias-bg-secondary,ButtonFace)",border:"1px solid var(--dsw-alias-border-l2,ButtonBorder)"}},"检查更新"));
      }
      function adapt(){
        for(const entry of ctx.slots.entries("settings.general.item")){
          if(entry.options?.id!=="current-version"||replacements.has(entry))continue;
          replacements.set(entry,entry.component);
          entry.component=VersionRow;
        }
      }
      const stop=ctx.slots.subscribe("settings.general.item",adapt);
      adapt();
      return ()=>{stop();for(const [entry,original] of replacements)if(entry.component===VersionRow)entry.component=original};
    }
    function apply(ctx) {
      const api=makeApi(ctx);
      ctx.effect(()=>{
        let timer, stopped=false, sequence=0;
        const publish=()=>{
          clearTimeout(timer);
          const current=++sequence;
          const send=async()=>{
            if(stopped||sequence!==current)return;
            try {
              const keys=(slot,key)=>ctx.slots.entriesOfSlot(slot).map(e=>e.options[key]).filter(v=>typeof v==="string");
              await api.action("sidebarSlots",{sidebar:keys("sidebar.panellist","id"),main:keys("main","key")});
            } catch {if(!stopped&&sequence===current)timer=setTimeout(send,3000);}
          };
          timer=setTimeout(send,100);
        };
        const off=["sidebar.panellist","main"].map(slot=>ctx.slots.subscribe(slot,publish));
        publish(); window.addEventListener("focus",publish);
        return ()=>{stopped=true;clearTimeout(timer);for(const fn of off)fn();window.removeEventListener("focus",publish);};
      },"侧栏插件加载核对");
      ctx.effect(()=>installUpdateSettings(ctx),"译禾小助手更新设置");
      ctx.effect(()=>installGeneralNavigation(ctx,api),"通用工作区会话归属");
      api.refreshOverview();
      ctx.inject(["modelDirectories"],scope=>scope.slots.inject("conversation.input.model.options",()=>scope.slots.register({
        name:"conversation.input.model.options",id:"yeehe-execution-model",
        inject:sessionId=>({api,sessionId,directory:scope.modelDirectories.directoryFor(sessionId)})},ExecutionModelOption)));
      ctx.slots.inject("conversation.input.left",()=>ctx.slots.register({name:"conversation.input.left",id:"yeehe-project-options"},ProjectInputOptions));
      ctx.inject(["commandUi"],scope=>registerGroupTemplates(scope,api));
      ctx.effect(()=>{
        const original=document.title;
        const update=()=>{
          const current=document.title, branded=(current||"译禾小助手").replace(/DeepSeek Harness/g,"译禾小助手");
          if(current!==branded)document.title=branded;
        };
        const observer=new MutationObserver(update);
        update();observer.observe(document.head,{childList:true,subtree:true,characterData:true});
        return()=>{observer.disconnect();if(document.title==="译禾小助手")document.title=original};
      },"工作台窗口标题");
      ctx.effect(()=>ctx.slots.registerFactory({name:"yeehe.workbench.surface",scope:"root",
        children:{"yeehe.workbench.tool":{kind:"list",scope:"root"},"yeehe.workbench.groups":{kind:"list",scope:"root"}}},
        props=>h(ProjectSurface,{...props,api,key:props.module})),"译禾工作台");
      ctx.effect(()=>ctx.slots.registerFactory({name:"yeehe.workbench.desktopSurface",scope:"root",
        children:{"yeehe.workbench.desktop":{kind:"list",scope:"root"}}},
        ({module,call,renderSlot})=>h("div",{key:module,style:{height:"100%",minWidth:0,overflow:"auto"}},
          renderSlot("yeehe.workbench.desktop",{module,call},{only:module,fallback:note("正在加载工具…")}))),"桌面 Excel 工具");
      ctx.effect(()=>ctx.slots.registerFactory({name:"yeehe.workbench.reportBody",scope:"root",
        children:{"yeehe.workbench.report":{kind:"list",scope:"root"}}},ReportRenderer),"译禾报告");
      for(const [i,[module,tool]] of Object.entries(modules).entries()){
        const id="yeehe-"+module+"-workbench";
        const surface=tool.desktop?"yeehe.workbench.desktopSurface":"yeehe.workbench.surface";
        const props=tool.desktop?{module,call:(op,args={})=>api.rpc("excel-desktop",{...args,module,op})}:{module};
        const native=module==="review"||module==="preprocess"||module==="feishu";
        const chatSlot="yeehe."+module+".chat";
        const chatChildren=module==="translate"?{children:{"yeehe.translation-preview.chat":{kind:"single",scope:"session"}}}:native?{children:{[chatSlot]:{kind:"single",scope:"session"}}}:{};
        ctx.slots.inject("main",()=>ctx.slots.register({name:"main",key:id,...chatChildren},
          ({SessionProvider,renderSlot,renderFactorySlot})=>{
            const nativeChat=(ref,id,project)=>h(SessionProvider,{session:ref,key:id},renderSlot(module==="translate"?"yeehe.translation-preview.chat":chatSlot,{project}));
            const ordinary=renderFactorySlot(surface,native||module==="translate"?{...props,nativeChat}:props);
            return module==="translate"?h(TranslationEntry,{api,SessionProvider,renderSlot},ordinary):ordinary;
          }));
        if(native)ctx.slots.inject(chatSlot,()=>ctx.slots.register({name:chatSlot,inject:()=>({api})},NativeConversation));
        ctx.slots.inject("sidebar.panellist",()=>ctx.slots.register({name:"sidebar.panellist",id,order:-60+i,label:tool.name},
          ({size})=>h(ToolIcon,{tool,size:size||16})));
      }
      ctx.slots.inject("yeehe.translation-preview.chat",()=>ctx.slots.register({name:"yeehe.translation-preview.chat",inject:()=>({api})},BoundPreviewChat));
      ctx.slots.inject("sidebar.brand.name",()=>ctx.slots.register({name:"sidebar.brand.name",priority:-10},()=>h("strong",null,"译禾小助手")));
      ctx.slots.inject("conversation.input.left",()=>ctx.slots.register({name:"conversation.input.left",id:"yeehe-project",
        inject:sessionId=>({api,sessionId})},props=>h(ChatHeader,{...props,key:props.sessionId})));
      ctx.effect(()=>{let active=true;const launch=setTimeout(async()=>{try{
        const preview=await api.isTranslationPreview();
        if(!active)return;
        if(preview){ctx.layout.selectPanel("yeehe-translate-workbench");return;}
      }catch{}},350);return()=>{active=false;clearTimeout(launch)}},"首次打开工作区");
      const tabId="@yeehe/dsh-workbench/report";
      ctx.effect(()=>ctx.sidebarRightTabs.register({id:tabId,kind:"yeeheReport",priority:"builtin",title:()=>"项目报告"}),"译禾报告标签页");
      ctx.slots.inject("sidebar.right.pane.tab",()=>ctx.slots.register({name:"sidebar.right.pane.tab",key:tabId,
        inject:sessionId=>({api,sessionId})},NativeReport));
    }
    return {inject:["slots","conversation","connection","sessions","workspaces","uiWorkspace","layout","sidebarRight","sidebarRightTabs","remote","remote.workspaceFiles","remote.credentials","remote.session"],apply};
  },
});
