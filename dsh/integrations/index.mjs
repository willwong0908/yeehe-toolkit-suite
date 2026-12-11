import {spawn} from 'node:child_process'
import {randomUUID} from 'node:crypto'
import {readFile} from 'node:fs/promises'
import {basename,dirname,isAbsolute,join,relative} from 'node:path'
import {fileURLToPath} from 'node:url'
import {defineTool} from '@deepseek-ai/dsh-tools'
import {BUNDLED_SKILL_RANK} from '@deepseek-ai/dsh-skill'
import {stage,stagedFile,discard,removeSessionFiles} from './staging.mjs'
import {installDirect} from './direct.mjs'
import {composerFile,copyForAgent,turnAttachments,removeChatInputs} from './chat-files.mjs'

export const name='yeehe-integrations'
export const inject=['tools','skills','systemPrompt','sandboxPolicy','yeeheWorkbench']
const here=dirname(fileURLToPath(import.meta.url))
const names={diff:'Diff 工具',search:'跨 Excel 搜索与合并',feishu:'飞书文件传输'}
const help = {
  diff: ['Diff 对比', '点左侧「Diff 对比」直接操作，或在通用对话里指定工作区中的两份文件。',
    '选择旧版和新版 Excel，也可选择两个目录按同名文件配对。行列顺序相同可按位置对比；行顺序可能变化时按业务键（例如条目 ID）匹配，再选要比较的列。运行后可筛选差异，查看改前和改后的内容，导出差异 Excel。可按要求在指定一侧的原表上高亮。', {inGeneralChat:true}],
  search: ['跨 Excel 检索与合并', '点左侧「跨 Excel 检索与合并」直接操作，或在通用对话里指定工作区文件夹。',
    '检索时选文件夹并输入关键词，可查看命中内容、来源文件和工作表。合并时先扫描文件夹的表头，选择要保留的列及顺序，再导出一个合并工作簿，每行附来源文件和来源工作表。', {inGeneralChat:true}],
  feishu: ['飞书文件传输', '点左侧「飞书文件传输」，按群名选择目标群。实际发送须在已选群的会话里完成。',
    '在群对话中添加或拖入文件，直接点发送即可由译禾小信鸽递送。单文件不超过 30 MB 时发送群附件，超过 30 MB 时追加到群专属云文档并发送链接。输入文字时由助手处理要求，例如根据附件起草一份项目进度表。确认草稿后，小信鸽创建文档或多维表格，给当前群编辑权并发送链接。',
    {prerequisite:'登录公司 memoQ 账号，账号必须拥有「通过 API 更新资源」权限。'}],
}
const operations={
  diff:{status:['resultId'],headers:['left','right'],compare:['left','right','mode','reference','fields','referenceB','fieldsB','unmatched','ignoreCase','trim'],
    page:['resultId','offset','limit','query'],export:['resultId','query'],highlight:['resultId','side','color','query'],open:['path','sheet','cell']},
  search:{status:['taskId'],scan:['folder'],search:['folder','query','limit'],merge:['folder','headers','keepFormat'],open:['path','sheet','cell']},
  feishu:{account:[],login:['username','password'],restore_account:['directory'],logout:[],groups:[],draft:['kind','title','body','template','fields','rows'],publish:['id'],
    begin:['name','size'],chunk:['id','offset','content'],discard:['id'],send:['id','file','staged','attachmentId'],status:['id'],
    sendAttachment:['id','reference','receiptId','staged'],prepareAttachment:['requestId','id','reference','receiptId','staged'],attached:[]},
}
const ownerOnly=new Set(['open','account','login','restore_account','logout','groups','begin','chunk','discard','sendAttachment','prepareAttachment'])
const globalOps=new Set(['account','login','restore_account','logout','groups'])
const ongoing = new Map()
const calls = new Map()
function activeCall(sessionId, delta) {
  const n=(calls.get(sessionId)||0)+delta
  if(n) calls.set(sessionId,n)
  else calls.delete(sessionId)
}
function python(payload,signal) {
  const timeout=AbortSignal.timeout(8*3600*1000)
  const env={}
  for(const key of ['PATH','SystemRoot','WINDIR','TEMP','TMP','LOCALAPPDATA','APPDATA','USERPROFILE','HOME','DSH_HOME','YEEHE_DSH_REPO','YEEHE_AI_REVIEW_HOME','SSL_CERT_FILE','REQUESTS_CA_BUNDLE'])
    if(process.env[key]) env[key]=process.env[key]
  if (payload.module === 'feishu') env.YEEHE_AI_REVIEW_DATA_ROOT = join(env.DSH_HOME || join(env.LOCALAPPDATA,'YeeheToolkit','DSH'),'yeehe-feishu')
  return new Promise((resolve,reject)=>{
    const child=spawn(process.env.YEEHE_PYTHON||'python',['-I','-X','utf8',join(here,'backend.py')],{
      cwd:here,windowsHide:true,env,stdio:['pipe','pipe','pipe'],signal:signal?AbortSignal.any([signal,timeout]):timeout})
    const chunks=[]
    let size=0, err=''
    child.stderr.setEncoding('utf8')
    child.stderr.on('data',part=>{err=(err+part).slice(-1200)})
    child.on('error',reject)
    child.stdin.on('error',error=>{if(error.code!=='EPIPE') reject(error)})
    child.stdout.on('data',chunk=>{
      size+=chunk.length
      if(size>16*1024*1024){child.kill();reject(new Error('结果过大，请缩小搜索范围或减少每页条数'))}
      else chunks.push(chunk)
    })
    child.on('close',code=>{
      try {
        const reply=JSON.parse(Buffer.concat(chunks).toString('utf8'))
        if(!reply.ok) throw new Error(reply.error||'操作未完成')
        if(code!==0) throw new Error('本地任务引擎提前退出')
        resolve(reply.data)
      } catch(error){reject(error instanceof SyntaxError?new Error(err.trim()?('本地任务引擎未返回结果\n'+err.trim()):'本地任务引擎未返回结果'):error)}
    })
    child.stdin.end(JSON.stringify(payload),'utf8')
  })
}
function toolArgs(input){
  if(!input||typeof input!=='object'||Array.isArray(input))throw new Error('请使用 {op, args} 调用。')
  const extra=Object.keys(input).filter(key=>key!=='op'&&key!=='args')
  if(extra.length)throw new Error('请把 '+extra.join('、')+' 放进 args。调用形式是 {op, args:{...}}。')
  return {op:input.op, args:input.args??{}}
}
function validate(module,op,args){
  if(!Object.hasOwn(operations[module],op) || !args || Array.isArray(args) || typeof args!=='object') throw new Error('操作格式无效')
  const allowed=operations[module][op]
  if(Object.keys(args).some(key=>!allowed.includes(key))) throw new Error('操作含有不支持的参数')
}
function isGeneralExcelSession(module,session){
  const header=session?.header
  return (module==='diff'||module==='search') && Boolean(session?.id) && !header?.parentId &&
    header?.origin!=='subagent' && typeof header?.cwd==='string' && isAbsolute(header.cwd)
}
function available(ctx,module,session){
  if(!session?.id)return false
  const project=ctx.yeeheWorkbench.getProject(session.id)
  return project ? project.module===module : isGeneralExcelSession(module,session)
}
async function perform(ctx,module,op,args,sessionId,exec,signal){
  activeCall(sessionId,1)
  try { return await performOperation(ctx,module,op,args,sessionId,exec,signal) }
  finally { activeCall(sessionId,-1) }
}
async function performOperation(ctx,module,op,args,sessionId,exec,signal){
  validate(module,op,args)
  await ctx.yeeheWorkbench.requireKey()
  if(exec && ownerOnly.has(op)) throw new Error('请在桌面面板使用此操作')
  if(module==='feishu' && globalOps.has(op)) return python({module,op,...args},signal)
  const session=exec?.agent?.session
  const general=isGeneralExcelSession(module,session) && !ctx.yeeheWorkbench.getProject(sessionId)
  const project=general ? null : await ctx.yeeheWorkbench.requireProject(sessionId,module)
  const base=general ? {module,op,sessionId:'native:'+session.id,workspace:session.header.cwd}
                     : {module,op,sessionId,workspace:project.cwd,groupId:project.groupId}
  if(exec && ctx.sandboxPolicy.resolve({session:exec.agent.session}).mode==='read-only' &&
      !['status','page','headers','compare','scan','search','attached'].includes(op)) throw new Error('当前会话处于只读模式')
  if(module==='feishu' && ['begin','chunk','discard'].includes(op)) return stage(sessionId,op,args)
  if(module==='feishu'&&op==='prepareAttachment'){
    const source=args.staged?await stagedFile(sessionId,args.id):await composerFile(ctx,project,args)
    const result=await copyForAgent(project,source,args.requestId)
    if(args.staged)await discard(sessionId,args.id)
    return result
  }
  if(module==='feishu'&&op==='attached')return {files:await turnAttachments(session||ctx.get('agents').get(sessionId).session,project)}
  if(exec && op==='highlight' && !await ctx.yeeheWorkbench.confirmAction(exec,'在比对结果的 '+(args.side||'B')+' 侧原工作簿中写入高亮标记？',{requiresWrite:true})) return {status:'cancelled'}
  const key=sessionId+'/'+(args.id||'')
  if(module==='feishu' && op==='status' && ongoing.has(key)){
    const job=ongoing.get(key)
    if(job.error) return {status:'failed',error:job.error}
    const progress=await python({...base,...args},signal)
    return progress.status?progress:{status:'preparing'}
  }
  if(module==='feishu' && (op==='send'||op==='sendAttachment')){
    if(ongoing.get(key)?.running) return {status:'uploading',id:args.id}
    if(op==='sendAttachment'&&!/^[a-f0-9-]{36}$/i.test(args.id||''))throw Error('文件任务编号无效。')
    if(args.attachmentId){
      const file=(await turnAttachments(session,project)).find(item=>item.id===args.attachmentId)
      if(!file||args.file||args.staged)throw Error('请选择本群本轮的附件。')
      args={id:args.id,file:file.file}
    }
    if(exec && (args.staged || !args.file)) throw new Error('请选择工作区相对文件路径')
    if(exec && !await ctx.yeeheWorkbench.confirmAction(exec,'由译禾小信鸽向「'+project.name+'」发送文件「'+args.file+'」？',{requiresWrite:true})) return {status:'cancelled'}
    const id=args.id||randomUUID()
    const source=args.staged?await stagedFile(sessionId,id):op==='sendAttachment'?await composerFile(ctx,project,args):{file:args.file}
    const jobKey=sessionId+'/'+id
    const run=()=>ctx.yeeheWorkbench.duringTask(async()=>{
      const result=await python({...base,op:'send',...source,id},exec?.signal)
      await ctx.yeeheWorkbench.recordTask(sessionId,module,{id,title:('发送 · '+result.name).slice(0,256),status:'completed'})
      if(args.staged) await discard(sessionId,id)
      return result
    })
    if(exec) return run()
    ongoing.set(jobKey,{running:true})
    void run().then(()=>ongoing.delete(jobKey),e=>ongoing.set(jobKey,{running:false,error:e.message}))
    return {status:'preparing',id}
  }
  if(module==='feishu' && op==='publish' && exec){
    const doc=await python({...base,op:'status',id:args.id},signal)
    if(!doc.title) throw new Error('草稿不存在')
    const preview=doc.kind==='bitable'?doc.fields.map(f=>f.name).join('、')+'；'+doc.rows.length+' 行':doc.body.slice(0,320)
    if(!await ctx.yeeheWorkbench.confirmAction(exec,'创建「'+doc.title+'」并由信鸽把可编辑链接发到「'+project.name+'」？\n'+preview,{requiresWrite:true})) return {status:'cancelled'}
  }
  const execute=()=>python({...base,...args},signal)
  const result=op==='publish'?await ctx.yeeheWorkbench.duringTask(execute):await execute()
  if (project && op==='compare') await ctx.yeeheWorkbench.recordTask(sessionId,module,{id:result.resultId,title:'Excel 比对 · '+result.total+' 处差异',status:'completed'})
  if (project && op==='merge') await ctx.yeeheWorkbench.recordTask(sessionId,module,{id:result.outputFile,title:'合并 '+result.rowCount+' 行',status:'completed'})
  if (op==='publish') await ctx.yeeheWorkbench.recordTask(sessionId,module,{id:result.id,title:result.title,status:'completed'})
  return result
}
export function apply(ctx){
  installDirect(ctx,python)
  const readPage=(source,signal)=>python({...source,module:'table',op:'read'},signal)
  ctx.provide('yeeheTableReader',{readPage})
  const skillTools=(skill,names)=>ctx.yeeheWorkbench?.skillTools?.(skill,names) ?? (()=>true)
  const legacyTable=skillTools('yeehe-search',['yeehe_read_table'])
  ctx.tools.register(defineTool({name:'yeehe_read_table',description:'为业务任务读取表格坐标和附件标识。只选列或浏览时显式传 view:"preview"：截断长单元格，每页约 12 列。省略 view 或传 view:"rows" 返回完整物理行。行游标 offset 从 0 开始，0 是第一行，翻页传入返回的 nextOffset。列游标 columnOffset 从 0 开始，预览未到表尾时传入返回的 nextColumnOffset，不要把第一页当成整表。',
    parameters:{view:{type:'string',enum:['preview','rows'],description:'preview 为截断分页；省略或 rows 返回完整物理行。'},file:{type:'string',description:'工作区文件路径，与 fileId 二选一。'},
      fileId:{type:'string',description:'当前会话的附件标识；只有一个表格附件时可省略。'},sheet:{type:'string'},
      offset:{type:'integer',description:'行游标，从 0 开始。下一页传入上次返回的 nextOffset。'},limit:{type:'integer',description:'每页 1 至 100 行，默认 20。'},
      columnOffset:{type:'integer',description:'列游标，从 0 开始。preview 每页约 12 列，下一页传入 nextColumnOffset。'},cellOffset:{type:'integer'},sheetOffset:{type:'integer'}},
    output:{schema:{type:'object',additionalProperties:true},render:(_args,v)=>[{type:'text',text:JSON.stringify(v)}]},
    execute:({file,fileId,view='rows',sheet,sheetOffset,offset,limit,columnOffset,cellOffset},exec)=>{
      if(file&&fileId)throw Error('读取工作区文件用 file，读取会话附件用 fileId，请选择其中一个。')
      const {session}=exec.agent
      const files=(!file||isAbsolute(file))?ctx.get('yeeheTranslationPreview')?.tableAttachments?.(session.id)||[]:[]
      let attachment
      if(!file){
        const matches=fileId?files.filter(ref=>ref.id===fileId||ref.name===fileId):files
        if(matches.length!==1){
          if(!files.length)throw Error('当前会话没有可读取的表格附件，请指定工作区文件。')
          return {state:'select_file',files:files.map(ref=>({fileId:ref.id,name:ref.name}))}
        }
        attachment=matches[0]
      }else if(isAbsolute(file)){
        attachment=files.find(ref=>ref.path&&relative(ref.path,file)==='')
      }
      if(attachment&&!attachment.path)throw Error('请重新添加该附件。')
      // Only genuine chat uploads may use their own cache directory. Local
      // references must pass the ordinary workspace boundary check in Python.
      const source=attachment&&!attachment.workspaceFile
        ?{workspace:dirname(attachment.path),file:basename(attachment.path),fileName:attachment.name}
        :{workspace:session.header.cwd,file:attachment?.path||file}
      return readPage({...source,sheet,view,sheetOffset,offset,limit,columnOffset,cellOffset},exec.signal).then(result=>{
        const name=attachment?.name||basename(file)
        const xls=/\.xls$/i.test(name)&&!/\.xlsx$/i.test(name)
        return {...result,...(attachment?{fileId:attachment.id,name}:{file,name}),
          ...(xls?{xlsNotice:'此预览直接读取原始 .xls。整表翻译会先转换成 .xlsx 再读取和回填；没有转换组件时翻译会要求先转换。两份内容不保证逐格相同，确定列时请以翻译工具返回的预览为准。'}:{})}
      })
    }
  }),{when:scope=>{
    const session=scope.agent?.session
    if(!session?.header?.cwd)return false
    const project=ctx.yeeheWorkbench.getProject(session.id)
    return project?['translate','review','preprocess','diff','search'].includes(project.module):legacyTable(scope)
  }})
  ctx.systemPrompt.section({name:'yeehe-table-input',order:219,text:({agent})=>{
    const module=agent?.session?.id&&ctx.yeeheWorkbench.getProject(agent.session.id)?.module
    return ['translate','review','preprocess'].includes(module)
      ? '按实际内容判断列和正文起始行。需要坐标时调用 yeehe_read_table({view:"preview"})，将该附件和映射直接交给业务任务。'
      : '普通文件使用 DSH 原生读写、搜索及 Office 技能。需要随附的 Office 库时调用 tools.load_workspace_dependencies({})。'
  }})
  ctx.systemPrompt.section({name:'yeehe-feishu-group',order:220,text:({agent})=>
    agent?.session?.id&&ctx.yeeheWorkbench.getProject(agent.session.id)?.module==='feishu'
      ?'这是译禾小信鸽的群工作会话。宿主已绑定当前群。收到文字时按用户本轮要求操作，附带文件仅作为本轮材料。需要操作飞书时使用 yeehe_feishu，按 yeehe-feishu 技能起草文档、表格或发送指定文件。目标群和授权由工具确定。只在工具回执成功后告诉用户已发送。':''
  })
  ctx.provide('yeeheFileIntake',{stage,stagedFile,discard,removeSessionFiles})
  for(const [module,title] of Object.entries(names)){
    ctx.effect(() => ctx.yeeheWorkbench.registerHelp(...help[module]), title+'使用说明')
    const cleanup = (project,op)=>python({module,op,sessionId:project.sessionId,workspace:project.cwd})
    ctx.effect(()=>ctx.yeeheWorkbench.registerCleaner(module,{
      async isBusy(project) {
        if(calls.has(project.sessionId) || [...ongoing].some(([key,job])=>job.running && key.startsWith(project.sessionId+'/'))) return true
        return (await cleanup(project,'_busy')).busy
      },
      async remove(project) {
        await cleanup(project,'_remove')
        if(module==='feishu') {
          await removeSessionFiles(project.sessionId)
          await removeChatInputs(project)
          for(const key of ongoing.keys()) if(key.startsWith(project.sessionId+'/')) ongoing.delete(key)
        }
      },
    }), '译禾'+title+'项目清理')
    const skillName='yeehe-'+module
    const skillPath=join(here,'skills',skillName,'SKILL.md')
    const skill={name:skillName,description:title+'的操作步骤与输入格式。',invocation:{modelInvocable:true,userInvocable:true},
      provider:skillName,source:'bundled',resourceBase:{kind:'directory',path:dirname(skillPath)}}
    ctx.skills.registerProvider(()=>({name:skillName,list:async()=>[{...skill,rank:BUNDLED_SKILL_RANK,locator:skillPath}],
      get:async()=>({...skill,content:await readFile(skillPath,'utf8')})}))
    const description=title+'。参数和示例见 '+skillName+'。调用形式是 {op, args}，业务字段放在 args 里。'+(module==='feishu'?'在所选群的项目会话中操作。':'可在当前工作区的普通对话或本功能项目中直接使用。')
    const loaded=skillTools(skillName,['yeehe_'+module])
    ctx.tools.register(defineTool({name:'yeehe_'+module,description,
      parameters:{op:{type:'string',required:true,enum:Object.keys(operations[module]).filter(op=>!ownerOnly.has(op)),description:'要执行的操作'},
                  args:{type:'object',properties:{},additionalProperties:true,description:Object.entries(operations[module]).filter(([op])=>!ownerOnly.has(op)).map(([op,keys])=>op+'('+keys.join(', ')+')').join('；')}},
      output:{schema:{type:'object',additionalProperties:true},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
      execute:(input,exec)=>{
        const {op,args}=toolArgs(input)
        return perform(ctx,module,op,args,exec.agent?.session?.id,exec,exec.signal)
      }}),
      {when:scope=>available(ctx,module,scope.agent?.session) &&
        (Boolean(ctx.yeeheWorkbench.getProject(scope.agent.session.id)) || loaded(scope))})
    ctx.inject(['connection'],host=>host.connection.fetch.register({
      path:'/api/yeehe/'+module,methods:['POST'],requestBody:'buffered',async fetch(req){
        const msg=await req.json().catch(()=>null)
        if(msg?.type!=='client-request'||typeof msg.rpcId!=='string'||msg.method!=='yeehe/'+module||!msg.payload)
          return new Response('Invalid request',{status:400})
        const reply=result=>Response.json({type:'server-response',rpcId:msg.rpcId,result})
        try{
          const {op,sessionId,...args}=msg.payload
          return reply({ok:true,value:await perform(ctx,module,op,args,sessionId,null,req.signal)})
        }catch(error){return reply({ok:false,error:{code:'yeehe/'+module,message:error.message,details:{}}})}
      }}))
  }
}
