import { existsSync, realpathSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { basename, dirname, isAbsolute, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineTool } from '@deepseek-ai/dsh-tools'
import { BUNDLED_SKILL_RANK } from '@deepseek-ai/dsh-skill'
import { workers } from './bridge.mjs'
import { registerReviewIntake } from './intake.mjs'
import { inspectOfficeInputs } from './office-inputs.mjs'
import { advanceReview, parallelBatches } from './advance.mjs'
import { runDriver, sameReviewModel } from './run-driver.mjs'

export const name = 'yeehe-review'
export const inject = ['tools','skills','settings','credentials','llm','jobs','sandboxPolicy','systemPrompt','yeeheWorkbench']
const skillPath = fileURLToPath(new URL('./skills/yeehe-review/SKILL.md',import.meta.url))
const str = {type:'string'}, req = {type:'string',required:true}, integer = {type:'integer'}
const strings = {type:'array',items:str}
const object = {type:'object',additionalProperties:true}
const mapping = {type:'object',additionalProperties:false,properties:{attachment_id:req,language:req,
  scope:{type:'string',description:'Excel 填实际工作表名；CSV、TSV 和 JSONL/NDJSON 填 table。JSONL 用 structure.headers 的字段索引，无需填表头行。'},header_row:integer,data_start_row:integer,source_language:str,source_column_index:integer,target_column_index:integer,reference_column_indexes:{type:'array',items:integer},
  source_pointer:str,target_pointer:str}}
const ops = {
  status:['查看当前审校项目的任务和语言、进度、待确认学习问题。',{}],
  readRows:['读取已入库的审校附件、文档段落或 JSONL 记录。offset 从 0 起，0 是第一行或第一段，翻页沿用 nextOffset。表格默认 view=preview，截断单元格并且每页约 12 列；列游标 columnOffset 从 0 起，用 nextColumnOffset 继续，不要把第一页当成整表。需要完整物理行时传 view:"rows"。textOffset 查看长段后文。',{attachmentId:req,sheet:str,view:{type:'string',enum:['preview','rows','window'],description:'省略或 preview 为截断分页；rows 返回完整物理行。'},offset:{...integer,description:'行或段落游标，从 0 开始。'},limit:integer,columnOffset:{...integer,description:'列游标，从 0 开始。预览约 12 列。'},cellOffset:integer,textOffset:integer}],
  inspect:['识别工作区审校文档、返回附件 ID 与预览；支持旧表格调用。',{files:{...strings,required:true}}],
  attached:['列出当前项目对话的附件。指定 fileId 可识别反馈结果表，或取得待审文件的 attachmentId 和实际内容。',{fileId:str,asReviewInput:{type:'boolean',description:'仅在用户明确要求把导出的结果表作为原始文本重新审校时使用。'}}],
  importFeedback:['导入本项目已填写 agree/disagree 的审校结果 Excel，理由可选。使用 attached 返回的 fileId。caseOnly 是本次直接记为个案的条数，learningSubmitted 表示已提交后台学习。',{fileId:req}],
  prepare:['按当前要求准备审校。映射的 attachment_id 可用聊天 fileId、已入库的 attachmentId 或项目表格相对路径。每条映射已给出文件时可省略 attachments。',{attachments:strings,text:str,
    mappings:{type:'array',items:mapping},sourceLanguage:str,targetLanguages:strings,requirements:str,template:str,termBase:str,translationMemory:str,remoteBases:strings}],
  start:[`对 prepare 返回的 runId 调用一次。传 exportFiles:true 导出 Excel，false 仅要统计；两者都会自动推进整个任务，最多并发 ${parallelBatches} 批。background 时结束本轮等通知，finished 时读取 reports。仅需分步启动时省略 exportFiles。用户明确要求续跑时，以原 runId 传 resume:true 补审未成功的条目，保留已审结果。`,{runId:req,resume:{type:'boolean'},exportFiles:{type:'boolean'}}],
  next:['分步启动时，用 start 返回的 runId 调用一次以推进整个任务。background 表示已在后台运行，结束本轮等通知。finished 含各语向统计；需要 Excel 时传 exportFiles:true。',{runId:req,exportFiles:{type:'boolean'}}],
  interruptRun:['停止指定审校任务，保留已提交结果。',{runId:req}],
  submit:['仅在工具返回需要你判断的 packet 时，用其 packetId 回传结构化判断；可用 context_requests 请求额外证据。自动调度的批次由插件提交。',{packetId:req,response:{...object,required:true}}],
  report:['按页读取审校结论。issue 为不通过，clean 为通过，ignored 单独筛出已忽略条目。请求失败单独计数。',{taskId:req,offset:integer,limit:integer,kind:{type:'string',enum:['all','issue','clean','ignored']}}],
  anchor:['读取追问所锚定的具体结果与反馈，仅限当前项目。',{taskId:req,resultId:req}],
  evidence:['查当前结果条目同源邻行、实际用例、术语或冻结规范。',{taskId:req,resultId:req,kind:{type:'string',enum:['search','terms','rules','neighbors']},query:str}],
  export:['导出当前审校报告 Excel 至工作区。',{taskId:req}],
  memory:['查看本项目的审校规范、案例和待确认反馈。',{}],
  lookupTM:['仅在需要核实历史译法时，用有歧义的原文短语搜索本任务选定的记忆库。',{runId:req,query:req,sourceLanguage:req,targetLanguage:req}],
}
const manual = new Set([...Object.keys(ops),'ignore','legacyDiscover','legacyList','legacyImport','legacyRuleSources','legacyRules','importLegacyRules','resources','feedbackFile','editMemory','restoreMemory','answerLearning','retryLearning','options'])
const ordinaryTable = name => /\.(?:xls[xm]?|csv|tsv|psv)$/i.test(name)
function projectFile(cwd, value) {
  if (typeof value !== 'string' || !value.trim() || isAbsolute(value) || value.split(/[\\/]/).includes('..')) return null
  const path = resolve(cwd, value)
  const child = relative(cwd, path)
  if (!child || child === '..' || child.startsWith('..'+sep) || isAbsolute(child)) return null
  try { return existsSync(path) ? realpathSync(path) : null } catch { return null }
}
function sameFile(left, right) {
  try { return !!left && !!right && realpathSync(left) === realpathSync(right) } catch { return false }
}
const readOnly = new Set(['readRows','status','report','anchor','evidence','memory','lookupTM'])
for (const op of ['projectMemoQ','projectMemoQLogin','projectMemoQLogout','listRemoteBases','setRemoteBases','saveTemplate',
  'pendingFiles','resumeAttachment','removeAttachment','resourceCatalog','learningActivity','memoryRevision']) manual.add(op)
async function identity(ctx,project,start,traditional) {
  // Detached learning uses the company account even when the specialist is managed.
  const learning=await ctx.yeeheWorkbench.legacyRoute({provider:'yeehe-auto',model:'auto'})
  if(!start)return {...learning,learningModel:learning.model}
  const selected=project.resources.executionModel||await ctx.yeeheWorkbench.projectModel(project.sessionId,'review')
  if(traditional&&selected.provider==='yeehe-managed')throw Error('请在项目对话中使用所选审校模型启动任务。')
  const route=selected.provider==='yeehe-managed'?selected:await ctx.llm.resolveCallConfig(selected)
  const connection=traditional?await ctx.yeeheWorkbench.legacyRoute(route):learning
  return {...connection,model:route.model,learningModel:traditional?route.model:learning.model,
    route,dedicated:!!project.resources.executionModel}
}
export function apply(ctx) {
  ctx.effect(() => ctx.yeeheWorkbench.registerHelp('AI 审校',
    '点左侧「AI 审校」，在旁边选择或新建审校项目。',
    '在项目聊天框粘贴原译文或添加文件。Agent 会读取文件并判断原译列和正文位置；也可以在聊天里直接指定工作表与列。在聊天框选源语种、目标语种和审校强度（默认中档），按需选择术语库和记忆库，写下本次要求后发送。完成后点「查看报告」，在右侧查看通过、不通过及修改建议。可忽略或追问具体条目，也可导出 Excel。'),
    'AI 审校使用说明')
  const pool=workers()
  const driver=runDriver()
  const humanTurns=new Map(), stoppedTurns=new Map(), interrupts=new Map()
  function stopTurn(sessionId,turn=humanTurns.get(sessionId)){
    stoppedTurns.set(sessionId,turn)
  }
  function assertCanRun(sessionId){
    if(stoppedTurns.has(sessionId)&&stoppedTurns.get(sessionId)===humanTurns.get(sessionId))
      throw Error('本轮审校已停止，等待用户发来新消息后才能重新启动。')
  }
  ctx.on('llm/stream',async function*(options,next){
    const sessionId=options.sessionId
    if(!options.purpose&&ctx.yeeheWorkbench.getProject(sessionId)?.module==='review'){
      const user=options.messages.findLast(message=>message.role==='user'&&message.source?.kind==='user')
      if(user?.id)humanTurns.set(sessionId,user.id)
    }
    yield* next()
  })
  function interrupt(project,runId,{block=true,turn=humanTurns.get(project.sessionId)}={}){
    const {sessionId}=project
    if(block)stopTurn(sessionId,turn)
    driver.stop(sessionId,runId)
    const key=sessionId+'/'+runId
    if(interrupts.has(key))return interrupts.get(key)
    const result=pool.call(project,'interruptRun',{runId}).then(result=>{
      if(result.tasks)publish(sessionId,result.tasks)
      return result
    }).finally(()=>interrupts.delete(key))
    interrupts.set(key,result)
    return result
  }
  function registerBackground(project,runId,pending,turn){
    const {sessionId}=project
    return ctx.jobs.start({owner:sessionId,kind:'review',label:'AI 审校',run:()=>{
      let cancellation
      return {
        cancel(){
          cancellation??=interrupt(project,runId,{turn}).catch(error=>ctx.logger.warn(error.message))
        },
        done:pending.then(async({value,error})=>{
          if(cancellation)await cancellation
          if(driver.current(sessionId)!==runId)return {status:'killed'}
          if(error){
            await interrupt(project,runId,{block:false})
            return {status:'failed',detail:error.message}
          }
          driver.stop(sessionId,runId)
          return {status:value.state==='finished'?'completed':'failed',
            result:JSON.stringify({state:value.state,runId,reports:value.reports})}
        })
      }
    }})
  }
  ctx.on('yeehe/execution-model-changed',project=>{
    const runId=driver.current(project.sessionId)
    if(project.module==='review'&&runId)return interrupt(project,runId)
  })
  ctx.on('session/event',(session,event)=>{
    if(!['model/selection','sandbox/mode','turn/end'].includes(event.type))return
    const project=ctx.yeeheWorkbench.getProject(session.id)
    if(project?.module!=='review')return
    const runId=driver.current(session.id)
    const stopped=event.type==='turn/end'&&['aborted','cancelled','canceled','interrupted'].includes(event.data.reason?.kind)
    const failed=event.type==='turn/end'&&['error','failed'].includes(event.data.reason?.kind)
    if(stopped)stopTurn(session.id)
    const readOnly=event.type==='sandbox/mode'&&ctx.sandboxPolicy.resolve({session}).mode==='read-only'
    if(runId&&(stopped||failed||readOnly||event.type==='model/selection'&&!project.resources?.executionModel))
      return interrupt(project,runId,{block:!failed})
  },{global:true})
  ctx.systemPrompt?.section({name:'yeehe-review-attachments',order:220,text:({agent})=>{
    const project=agent?.session?.id&&ctx.yeeheWorkbench.getProject(agent.session.id)
    if(project?.module!=='review')return ''
    const r=project.resources||{}
    return [
      '当前审校语向（来自聊天框）：'+JSON.stringify({sourceLanguage:r.sourceLanguage||'auto',targetLanguage:r.targetLanguage||'auto'}),
      ctx.get('yeeheTableReader')
        ? '普通 Excel、CSV、TSV 用 yeehe_read_table({view:"preview"}) 查看一次，已知映射可直接准备。把返回的 fileId 或工作区 file 用作 prepare 的 attachment_id。'
        : '用 yeehe_review_attached 识别聊天附件，工作区文件用 inspect。已有预览足够判断时直接准备审校。',
      'prepare 按所选语向和实际内容填写每张表的 scope、从零开始的列索引、header_row（无表头为 0）及 data_start_row（从 1 开始）。收到已填写的反馈表且用户要求学习时用 importFeedback；只预览则展示。读取文档、识别反馈表及报告细节可加载 yeehe-review 技能。',
      '交付用 yeehe_review_start({runId,exportFiles:true})。background 时等待通知，finished 时交付 reports。',
      '后台回执和任务停止通知都不是用户要求。停止或中断后禁止自动重新准备或启动。仅当用户在新消息明示继续时，用 status 查询原 runId，再以 resume:true 继续。'
    ].join('\n')
  }})
  const knownStatuses = new Map()
  const deleting = new Set()
  const unregister = ctx.yeeheWorkbench.registerCleaner('review',{
    async isBusy(project) {
      return Boolean((await pool.call(project,'isBusy',{})).busy)
    },
    async remove(project) {
      deleting.add(project.sessionId)
      try {
        if ((await pool.call(project,'isBusy',{})).busy) throw new Error('审校或学习任务仍在运行，请结束后删除项目。')
        await pool.stop(project)
        await pool.call(project,'deletePrivateProject',{})
      } finally {
        deleting.delete(project.sessionId)
      }
    }
  })
  ctx.on('dispose',unregister)
  function publish(sessionId, tasks) {
    for (const task of tasks || []) {
      const id = task.id || task.task_id
      const status = ({completed_with_errors:'completed',recovering:'running'})[task.status] || task.status || 'pending'
      const report = Boolean(task.exportable || ['completed','failed','interrupted'].includes(status))
      const title = '审校报告 · ' + task.target_language + (task.status==='completed_with_errors'?' · 部分失败':'')
      const key = sessionId + '/' + id
      const state = title + '/' + status + '/' + report
      if (knownStatuses.get(key) === state) continue
      ctx.yeeheWorkbench.recordTask(sessionId,'review',{id,title,status,report})
      knownStatuses.set(key,state)
    }
  }
  ctx.on('dispose',()=>{driver.close();pool.close()})
  async function executePacket(project,packet,signal){
    const {sessionId}=project
    const messages=packet.messages.map(({role,content})=>({role,content}))
    if(packet.hasTM)messages.unshift({role:'system',content:'仅当历史用词确实影响判断时，可先返回 {"tm_queries":["原文短语"]}，最多三条。否则直接按原规则给出完整 items。'})
    if(packet.batchBounds)messages.unshift({role:'system',content:'返回审校判定时先写顶层 context_requests 数组（无需查证时写 []），再写 items。每项只写要求的字段，按输入编号对应。'})
    const index=messages.length-1
    const batch=packet.batchBounds && {index,field:'items',bounds:packet.batchBounds,partialReview:true,allowTM:packet.hasTM,idempotencyKey:String(packet.packetId)}
    const generate=()=>ctx.yeeheWorkbench.executionJson(packet.route,sessionId,messages,'yeehe-review',signal,batch,
      {runId:packet.runId,batchNo:packet.batchNo,packetId:packet.packetId})
    let result=await generate()
    if(packet.hasTM&&Array.isArray(result.tm_queries)&&!result.items){
      const evidence=[]
      for(const query of [...new Set(result.tm_queries)].slice(0,3)){
        if(typeof query!=='string'||!query.trim()||query.length>256)throw Error('审校模型返回了无效的记忆库查询。')
        evidence.push({query,...await pool.call(project,'lookupTM',{runId:packet.runId,sourceLanguage:packet.sourceLanguage,targetLanguage:packet.targetLanguage,query})})
      }
      messages.push({role:'user',content:'记忆库查证结果如下。结合实际证据提交最终 items。\n'+JSON.stringify(evidence)})
      if(batch)batch.allowTM=false
      result=await generate()
    }
    if(!Array.isArray(result.items))throw Error('审校模型返回的批次缺少 items，请重试。')
    signal.throwIfAborted()
    const {recovery,...response}=result
    await pool.call(project,'submitExecution',{packetId:packet.packetId,response})
    return {...(recovery && {recovery}),state:'submitted',taskId:packet.taskId,kind:packet.kind,model:packet.route.model,count:result.items.length}
  }
  async function judgePacket(project,packet,signal) {
    if(!packet.route)return packet
    const {sessionId}=project
    const selected=ctx.yeeheWorkbench.getProject(sessionId).resources.executionModel
    const current=selected?.provider==='yeehe-managed'?selected:await ctx.llm.resolveCallConfig(selected||await ctx.yeeheWorkbench.projectModel(sessionId,'review'))
    if(!!selected!==!!packet.dedicated||!sameReviewModel(current,packet.route)){
      await interrupt(project,packet.runId)
      throw Error('审校模型已更改，旧任务已停止，请使用当前模型重新发起审校。')
    }
    signal.throwIfAborted()
    try{return await executePacket(project,packet,signal)}
    catch(error){
      if(signal.aborted)throw error
      if(ctx.yeeheWorkbench.shouldPauseForGatewayError(error)){
        // advanceReview cancels the other packets. The owner persists the interrupt
        // after receiving this error; stopping the driver here would replace the
        // provider's explanation with a generic cancellation in the foreground/job.
        stopTurn(sessionId)
        throw error
      }
      let reason
      if(error.settled||error.billedPartial)reason='settled'
      else if(error.finishReason==='length')reason='truncated'
      else if(error.code==='model_batch_incomplete')reason='incomplete'
      else if(error.code==='managed_service_unavailable')reason='unavailable'
      else if(error.name==='TimeoutError' || error.code==='ETIMEDOUT' || error.finishReason==='stream_interrupted')reason='unconfirmed'
      else if(typeof error.modelReply==='string')reason='invalid_json'
      await pool.call(project,'failExecution',{packetId:packet.packetId,reason})
      // A settled incomplete reply fails this packet only. The ledger is not
      // holding the account, so the rest of the run continues.
      const settled=error.code==='managed_model_settled_incomplete'
      return {state:'execution_failed',taskId:packet.taskId,model:packet.route.model,
        error:settled?error.message:'指定审校模型未成功返回本批结果。请在任务报告中查看失败条目。'}
    }
  }
  async function call(sessionId,op,args,signal) {
    const work=['prepare','start','next','submit'].includes(op)
    if(work){assertCanRun(sessionId);signal?.throwIfAborted()}
    if(op!=='interruptRun')await ctx.yeeheWorkbench.requireKey()
    const project=await ctx.yeeheWorkbench.requireProject(sessionId,'review')
    if (deleting.has(sessionId)) throw new Error('项目正在删除')
    if(op==='inspectStaged'||op==='inspect'){
      const inspected=await inspectOfficeInputs(ctx.get('officeKit'),project,op,args,signal,(operation,input)=>pool.call(project,operation,input))
      if(inspected)return inspected
    }
    if(op==='importFeedback'){
      const files=ctx.get('yeeheTranslationPreview')?.reviewAttachments(sessionId)||[]
      const file=files.find(f=>f.id===args.fileId)
      if(!file?.path)throw Error('当前对话找不到这份附件，请添加审校反馈结果表。')
      if(!/\.xlsx$/i.test(file.name))throw Error('请选择填写了反馈的审校结果 Excel（.xlsx）。')
      args={path:file.path}
    }
    if(op==='interruptRun')return interrupt(project,args.runId)
    const model = ['start','next','submit','ignore','answerLearning','retryLearning','feedbackFile','importFeedback'].includes(op) ? await identity(ctx,project,op==='start',args.mode==='traditional') : undefined
    if(work){assertCanRun(sessionId);signal?.throwIfAborted()}
    if(op==='next'){
      if(!args.runId || driver.current(sessionId)!==args.runId)throw Error('请先成功启动本次审校，再使用 start 返回的 runId。')
      const runId=args.runId
      const turn=humanTurns.get(sessionId)
      let cancellation
      const abort=()=>{cancellation??=interrupt(project,runId,{turn}).catch(error=>ctx.logger.warn(error.message))}
      signal?.addEventListener('abort',abort,{once:true})
      if(signal?.aborted)abort()
      let result
      try{result=await driver.poll(sessionId,runId,async runSignal=>{
        runSignal.throwIfAborted()
        const delivery=ctx.yeeheWorkbench.taskDelivery?.(project,'AI 审校')
        const track=value=>{
          delivery?.update('正在审校',value.progress?.done,value.progress?.total)
          return value
        }
        try {
          const response=track(await pool.call(project,op,args,model))
          const finished=await advanceReview(response,{
            signal:runSignal,runId,next:async(runId,inFlight)=>track(await pool.call(project,'next',{runId,inFlight})),
            judge:(packet,signal)=>judgePacket(project,packet,signal)
          })
          runSignal.throwIfAborted()
          if(finished.tasks)publish(sessionId,finished.tasks)
          if(finished.state==='finished'){
            delivery?.update(args.exportFiles?'正在导出报告':'正在汇总结果')
            const summary=await pool.call(project,'finishSummary',{runId,exportFiles:args.exportFiles===true})
            const failed=summary.reports.reduce((sum,row)=>sum+(row.counts.failed||0),0)
            const exportError=summary.reports.some(row=>row.exportError)
            const files=summary.reports.map(row=>row.outputFile).filter(Boolean)
            delivery?.finish(exportError?'报告导出异常':failed?'已结束，'+failed+' 条请求失败':files.length?'报告已导出':'审校已完成',
              files,exportError||failed?'partial':'completed')
            return {state:'finished',runId,reports:summary.reports,tasks:finished.tasks}
          }
          delivery?.finish(finished.state==='packet'?'等待提交判定':'本轮已结束',[],'stopped')
          return finished
        } catch(error) {
          delivery?.finish(runSignal.aborted?'已中止':'审校失败',[],runSignal.aborted?'stopped':'failed')
          throw error
        }
      },pending=>registerBackground(project,runId,pending,turn)).catch(async error=>{
        if(driver.current(sessionId)===runId)await interrupt(project,runId,{block:false})
        throw error
      })}finally{
        signal?.removeEventListener('abort',abort)
        if(cancellation)await cancellation
      }
      if(['finished','superseded','interrupted','not_started'].includes(result.state))driver.stop(sessionId,runId)
      return result
    }
    const response = await pool.call(project,op,args,model)
    if(op==='export'&&response.outputFile)ctx.yeeheWorkbench.taskDelivery?.(project,'AI 审校')?.finish('报告已导出',[response.outputFile])
    if (response.tasks) publish(sessionId,response.tasks)
    if(op==='start'&&args.mode==='agent'){
      driver.bind(sessionId,args.runId)
      if(signal?.aborted||(stoppedTurns.has(sessionId)&&stoppedTurns.get(sessionId)===humanTurns.get(sessionId))){
        await interrupt(project,args.runId)
        signal?.throwIfAborted()
        assertCanRun(sessionId)
      }
    }
    return response
  }
  const coreTools=new Set(['status','prepare','start','interruptRun','anchor','importFeedback'])
  registerReviewIntake(ctx,call)
  for (const [op,[description,parameters]] of Object.entries(ops)) {
    const toolName='yeehe_review_'+op
    const skillVisible=coreTools.has(op)?null:ctx.yeeheWorkbench.skillTools?.(name,[toolName])
    ctx.tools.register(defineTool({name:toolName,description,parameters,
      output:{schema:object,render:(_args,out)=>[{type:'text',text:JSON.stringify(out)}]},
      async execute(args,exec) {
        const session=exec.agent?.session
        if (!session?.id) throw new Error('请在审校项目对话中操作。')
        if (!readOnly.has(op) && op!=='interruptRun' && !(op==='attached'&&!args.fileId) && ctx.sandboxPolicy.resolve({session}).mode==='read-only') throw new Error('当前会话处于只读模式。')
        const resolveAttachment=async id=>{
          const files=ctx.get('yeeheTranslationPreview')?.reviewAttachments(session.id)||[]
          const cwd=ctx.yeeheWorkbench.getProject(session.id)?.cwd
          let file=files.find(f=>f.id===id)
          if(!file?.path){
            const named=files.filter(f=>f.name===id||f.name===basename(String(id)))
            if(named.length>1)throw Error('同名附件有多个，请用附件 ID 区分。')
            const disk=cwd&&op==='prepare'&&ordinaryTable(id)?projectFile(cwd,id):null
            if(named.length===1&&disk&&!sameFile(named[0].path,disk))
              throw Error('「'+basename(String(id))+'」同时对应聊天附件和项目内另一份文件。请用附件 ID 指定聊天附件，或用能区分的项目路径指定工作区文件。')
            if(named.length===1)file=named[0]
          }
          let inspected
          if(file?.path){
            if(ctx.sandboxPolicy.resolve({session}).mode==='read-only')throw Error('识别聊天附件需要写入审校项目，请切换到允许工作区修改的模式。')
            inspected=await call(session.id,'inspectStaged',{
              path:file.path,name:file.name,chatFileId:file.id,detectFeedback:true,physical:true,tablePreview:false,
            },exec.signal)
          }else if(op==='prepare'&&ordinaryTable(id)){
            inspected=await call(session.id,'inspect',{files:[id],physical:true,tablePreview:false,detectFeedback:true},exec.signal)
          }else{
            return id
          }
          if(inspected.kind==='feedbackWorkbook')throw Error('此文件是审校反馈表。聊天中的反馈表可用 yeehe_review_importFeedback 导入；需要重新审校时请先明确指定。')
          const attachmentId=inspected.files?.[0]?.attachmentId
          if(!attachmentId)throw Error('附件识别未返回审校附件 ID，请用 yeehe_review_attached 查看识别结果。')
          return attachmentId
        }
        if(op==='attached'){
          await ctx.yeeheWorkbench.requireKey()
          const files=ctx.get('yeeheTranslationPreview')?.reviewAttachments(session.id)||[]
          if(!args.fileId)return {files:files.map(({id,name})=>({id,fileId:id,name}))}
          const file=files.find(f=>f.id===args.fileId)
          if(!file?.path)throw Error('当前会话找不到此附件，请重新添加。')
          const inspected=await call(session.id,'inspectStaged',{path:file.path,name:file.name,chatFileId:file.id,detectFeedback:!args.asReviewInput,physical:true})
          return {...inspected,fileId:file.id}
        }
        if(op==='readRows'){
          const attachmentId=await resolveAttachment(args.attachmentId)
          const pageArgs={...args,...(args.view===undefined?{view:'preview'}:{}),...(attachmentId!==args.attachmentId?{attachmentId}:{})}
          const rows=await call(session.id,op,pageArgs,exec.signal)
          return attachmentId!==args.attachmentId?{...rows,attachmentId}:rows
        }
        if(op==='prepare'){
          const ids=new Set([...(args.attachments||[]),...(args.mappings||[]).map(mapping=>mapping.attachment_id)])
          const resolved=new Map()
          for(const id of ids)resolved.set(id,await resolveAttachment(id))
          args={...args,attachments:(args.attachments||[...ids]).map(id=>resolved.get(id)),
            ...(args.mappings?{mappings:args.mappings.map(mapping=>({...mapping,attachment_id:resolved.get(mapping.attachment_id)}))}:{})}
        }
        if(op==='start'){
          const {exportFiles,...startArgs}=args
          const started=await call(session.id,'start',{...startArgs,mode:'agent'},exec.signal)
          if(exportFiles===undefined)return started
          return call(session.id,'next',{runId:startArgs.runId,exportFiles},exec.signal)
        }
        return call(session.id,op,['prepare','inspect'].includes(op)?{...args,physical:true}:args,exec.signal)
      }}),{when:scope=>{
        const id=scope.agent?.session?.id
        if(!id||ctx.yeeheWorkbench.getProject(id)?.module!=='review')return false
        if(!skillVisible||!ctx.get('yeeheTableReader'))return true
        if((op==='next'||op==='submit')&&driver.current(id))return true
        return skillVisible(scope)
      }})
  }
  const skill={name,description:'读取多语言文件并确认映射，并发审校、按需查证、导出和回溯结果。',invocation:{modelInvocable:true,userInvocable:true},
    provider:name,source:'bundled',resourceBase:{kind:'directory',path:dirname(skillPath)}}
  ctx.skills.registerProvider(()=>({name,list:async()=>[{...skill,rank:BUNDLED_SKILL_RANK,locator:skillPath}],
    get:async()=>({...skill,content:await readFile(skillPath,'utf8')})}))
  ctx.inject(['connection'],host=>host.connection.fetch.register({
    path:'/api/yeehe/review',methods:['POST'],requestBody:'buffered',
    async fetch(req) {
      const msg=await req.json().catch(()=>null)
      if (msg?.type!=='client-request'||msg.method!=='yeehe/review'||typeof msg.rpcId!=='string'||!msg.payload)
        return new Response('Invalid review request',{status:400})
      const wrap=result=>Response.json({type:'server-response',rpcId:msg.rpcId,result})
      try {
        const {sessionId,op,...args}=msg.payload
        if (!manual.has(op)) throw new Error('未知审校操作')
        return wrap({ok:true,value:await call(sessionId,op,args)})
      } catch(e) { return wrap({ok:false,error:{code:'yeehe/review-error',message:e.message,details:{}}}) }
    }
  }))
}

