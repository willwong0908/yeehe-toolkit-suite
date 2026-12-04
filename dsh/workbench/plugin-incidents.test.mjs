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
