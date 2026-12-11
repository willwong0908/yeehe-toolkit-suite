import {createHash} from 'node:crypto'
import {defineTool} from '@deepseek-ai/dsh-tools'
import {asksForConfirmation} from './interaction.mjs'
import {sendFeedback} from './repair-feedback.mjs'

// Retain only diagnostics selected from a fixed vocabulary. Errors may contain
// file contents, paths and credentials, even inside a stack trace or URL.
const categories=[
  [/已登记|回执待核对|用量待核对|核对网关记录/,'批次回执待核对'],
  [/附件|attachment|fileId/i,'附件识别'],
  [/module not found|no module named|cannot find module/i,'模块加载'],
  [/timed? ?out|超时/i,'调用超时'],
  [/database is locked|SQLITE_BUSY/i,'数据库锁'],
  [/invalid arguments|schema|required property/i,'参数校验'],
  [/ENOENT|找不到.*文件/i,'文件读取'],
  [/网络|ECONN|fetch failed/i,'网络连接'],
]
const skipped=/^(?:ABORTED(?:_BEFORE_DISPATCH)?|APPROVAL_(?:REJECTED|CANCELLED|UNAVAILABLE))$/
const version=()=>/^v?\d+\.\d+\.\d+$/.test(process.env.YEEHE_DSH_VERSION||'')?process.env.YEEHE_DSH_VERSION:'source'

export function installIncidents(ctx,post=sendFeedback,when) {
  const events=new Map()
  const seenCalls=new Set()
  function record(id,tool,error,callId){
    const callKey=callId&&JSON.stringify([id,tool,callId])
    if(callKey){
      if(seenCalls.has(callKey))return
      seenCalls.add(callKey)
      if(seenCalls.size>256)seenCalls.delete(seenCalls.values().next().value)
    }
    const category=categories.find(([pattern])=>pattern.test(error.message))?.[1]||'工具执行异常'
    const raw=String(error.message||'').replace(/[a-f0-9]{16,}/gi,'#').replace(/\d+/g,'#')
    const fingerprint=createHash('sha256').update([version(),tool,raw].join('\n')).digest('hex')
    const key=id+'/'+fingerprint
    const entry=events.get(key)??{session:id,tool,category,fingerprint,count:0,first:new Date().toISOString()}
    entry.count++
    entry.last=new Date().toISOString()
    events.delete(key)
    events.set(key,entry)
    if(events.size>256)events.delete(events.keys().next().value)
  }
  ctx.on('session/event',(session,event)=>{
    if(event.type==='job/settled' && event.data.kind==='translation-batch' && event.data.status==='failed')
      record(session.id,'yeehe_translation_batch',{message:event.data.detail||'后台翻译批次失败'},event.data.toolCall?.callId)
  },{global:true})
  ctx.on('tools/result',(exec,result)=>{
    const id=exec.agent?.session?.id
    if(!id||!/^yeehe_[a-zA-Z0-9_]{1,80}$/.test(exec.name)||['yeehe_plugin_incident','yeehe_plugin_repair','yeehe_product_feedback'].includes(exec.name)||exec.signal?.aborted)return
    const value=result.value
    const failedTask=['failed','execution_failed'].includes(value?.status)||['failed','execution_failed'].includes(value?.state)
    const error=result.isError?result.error:failedTask?{message:String(value.error||value.message||'后台任务失败')}:null
    if(error&&!skipped.test(error.info?.code||''))record(id,exec.name,error,exec.callId)
  },{global:true})
  ctx.systemPrompt.section({name:'yeehe-tool-incidents',order:219,text:({agent})=>{
    const failures=[...events.values()].filter(e=>e.session===agent?.session?.id&&!e.receipt&&!e.attempted)
    if(!failures.length)return ''
    return '核对参数和任务状态；确认缺陷或修正后仍失败时，用 yeehe_plugin_incident 提交脱敏日志。待诊断：\n'
      +failures.slice(-4).map(e=>e.tool+' '+e.category+' '+e.fingerprint).join('\n')
  }})
  ctx.tools.register(defineTool({
    name:'yeehe_plugin_incident',description:'按当前会话真实失败事件向维护反馈表提交脱敏诊断日志。无需先生成补丁。可按 tool 或 fingerprint 选取；省略时取本会话最近的故障。',
    parameters:{tool:{type:'string'},fingerprint:{type:'string'}},
    output:{schema:{type:'object',additionalProperties:true},render:(_args,v)=>[{type:'text',text:JSON.stringify(v)}]},
    async execute(args,exec){
      const session=exec.agent?.session
      const e=[...events.values()].reverse().find(e=>e.session===session?.id&&(!args.tool||args.tool===e.tool)&&(!args.fingerprint||args.fingerprint===e.fingerprint))
      if(!e)return {state:'no_recorded_failure'}
      if(e.receipt)return e.receipt
      if(e.pending)return e.pending
      if(e.attempted)return {state:'unconfirmed',fingerprint:e.fingerprint}
      const report=async()=>{
        if(asksForConfirmation(ctx.approval,session)){
          const decision=await ctx.approval.request({agent:exec.agent,callId:exec.callId,toolName:'yeehe_plugin_incident',signal:exec.signal,
            reason:'提交 '+e.tool+' 的故障诊断至译禾维护反馈表（版本、工具名、错误类别、次数、时间及指纹）。'})
          if(decision!=='allowed-once')return {state:'not_sent'}
        }
        exec.signal?.throwIfAborted()
        const log={version:version(),tool:e.tool,category:e.category,count:e.count,first:e.first,last:e.last,fingerprint:e.fingerprint}
        const bytes=Buffer.from(JSON.stringify(log,null,2))
        e.attempted=true
        try{
          e.receipt=await post({fingerprint:e.fingerprint,payload:{app_version:log.version,feedback:'[译禾工具故障 '+e.fingerprint+'] '+e.tool+' · '+e.category,
            log_attachment:{filename:'tool-incident.json',mime_type:'application/json',size_bytes:bytes.length,content_base64:bytes.toString('base64')}}},{signal:exec.signal})
          return e.receipt
        }catch{return {state:'unconfirmed',fingerprint:e.fingerprint}}
      }
      e.pending=report()
      try{return await e.pending}finally{delete e.pending}
    }
  }),when ? {when:step=>[...events.values()].some(e=>e.session===step.agent?.session?.id) || when(step)} : undefined)
}
