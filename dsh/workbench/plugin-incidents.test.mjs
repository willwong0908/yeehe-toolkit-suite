import assert from 'node:assert/strict'
import test from 'node:test'
import {registerHooks} from 'node:module'

const hook=registerHooks({resolve(name,ctx,next){
  return name==='@deepseek-ai/dsh-tools'?{url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}:next(name,ctx)
}})
const {installIncidents}=await import('./plugin-incidents.mjs')
hook.deregister()

test('tool failures are session scoped, redacted, cancellable and deduplicated',async()=>{
  let listener,tool,section,calls=0
  const ctx={on:(_,fn)=>{listener=fn},tools:{register:def=>{tool=def}},systemPrompt:{section:def=>{section=def}},
    approval:{config:{policy:'ask'},overrideOf:()=>undefined,request:()=>"rejected"}}
  installIncidents(ctx,async({payload})=>{
    calls++
    const log=JSON.parse(Buffer.from(payload.log_attachment.content_base64,'base64'))
    assert.equal(log.category,'附件识别')
    assert.equal(log.count,2)
    assert.doesNotMatch(JSON.stringify(log)+payload.feedback,/sensitive/)
    return {submitted:true,record_id:'recTest'}
  })
  const exec={agent:{session:{id:'a'}},name:'yeehe_review_readRows'}
  const send=()=>tool.execute({},exec)
  listener(exec,{isError:true,error:{info:{code:'ABORTED'},message:'x'}})
  assert.equal((await send()).state,'no_recorded_failure')
  for(let i=0;i<2;i++)listener(exec,{isError:true,error:{message:'附件 sensitive does not exist'}})
  assert.match(section.text(exec),/待诊断/)
  assert.equal((await tool.execute({},{agent:{session:{id:'b'}}})).state,'no_recorded_failure')
  assert.equal((await send()).state,'not_sent')
  assert.equal(calls,0)
  ctx.approval.config.policy='never'
  const receipts=await Promise.all([send(),send(),send()])
  assert(receipts.every(r=>r.record_id==='recTest'))
  assert.equal(calls,1)
  assert.doesNotMatch(section.text(exec),/待诊断/)
})

test('a detached translation failure can be reported once even if its foreground error arrives too',async()=>{
  const listeners={}
  let incident,logged
  const ctx={on:(event,fn)=>{listeners[event]=fn},tools:{register:def=>{incident=def}},systemPrompt:{section(){}},
    approval:{config:{policy:'never'},overrideOf:()=>undefined}}
  installIncidents(ctx,async({payload})=>{
    logged=JSON.parse(Buffer.from(payload.log_attachment.content_base64,'base64'))
    return {record_id:'recBackground'}
  })
  const session={id:'project'},exec={agent:{session},name:'yeehe_translation_batch',callId:'sub-1'}
  const finish=status=>listeners['session/event'](session,{type:'job/settled',data:{kind:'translation-batch',status,
    toolCall:{callId:exec.callId},detail:'上一笔用量待核对 confidential'}})
  finish('killed')
  assert.equal((await incident.execute({},exec)).state,'no_recorded_failure')
  finish('failed')
  listeners['tools/result'](exec,{isError:true,error:{message:'上一笔用量待核对 confidential'}})
  assert.equal((await incident.execute({},exec)).record_id,'recBackground')
  assert.equal(logged.category,'批次回执待核对')
  assert.equal(logged.count,1)
  assert.doesNotMatch(JSON.stringify(logged),/confidential/)
})
