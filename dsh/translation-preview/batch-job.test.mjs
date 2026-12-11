import assert from 'node:assert/strict'
import {mkdtempSync,rmSync} from 'node:fs'
import {registerHooks} from 'node:module'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'

const hook=registerHooks({resolve(specifier,context,next){
  if(specifier==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}
  return next(specifier,context)
}})
let apply
try{({apply}=await import('./index.mjs'))}finally{hook.deregister()}

function host(t,generate){
  const dir=mkdtempSync(join(tmpdir(),'translation-batch-job-'))
  t.after(()=>rmSync(dir,{recursive:true,force:true}))
  for(const [key,value] of Object.entries({DSH_HOME:dir,YEEHE_TRANSLATION_PREVIEW:'1',YEEHE_TRANSLATION_PREVIEW_PROJECT:dir})){
    const previous=process.env[key]
    process.env[key]=value
    t.after(()=>{if(previous===undefined)delete process.env[key];else process.env[key]=previous})
  }
  const project={module:'translate',cwd:dir,resources:{executionModel:{provider:'yeehe-managed',model:'writer'}}}
  const tools={},events={},jobs=new Map(),id='trial'
  let waitForCompletion=false, mode='workspace-write'
  apply({
    jobs:{start(spec){const key='job-'+jobs.size;jobs.set(key,spec.run({}));return key},
      async wait(key,timeout){assert.ok(timeout>0&&timeout<120_000);if(waitForCompletion)await jobs.get(key).done}},
    sandboxPolicy:{resolve:()=>({mode})},llm:{},
    effect(){},provide(){},inject(){},get(){},on:(event,fn)=>{events[event]=fn},tools:{register:tool=>{tools[tool.name]=tool}},
    yeeheWorkbench:{getProject:()=>project,requireProject:()=>project,registerCleaner:()=>()=>{},executionJson:generate}
  })
  return {jobs,events,readOnly(){mode='read-only';events['session/event']({id},{type:'sandbox/mode'})},inline(){waitForCompletion=true},
    async turn(turnId){
      const messages=[{id:turnId,role:'user',source:{kind:'user'},content:[{type:'text',text:'Translate selected rows.'}]}]
      await Array.fromAsync(events['llm/stream']({sessionId:id,messages},async function*(){}))
    },
    batch:(args,signal)=>tools.yeehe_translation_batch.execute(args,{agent:{session:{id}},signal}),
    status:(batchId,session=id)=>tools.yeehe_translation_batch_status.execute({batchId},{agent:{session:{id:session}}})
  }
}
const args={sourceLanguage:'en',targetLanguage:'zh',rows:[{source:'Open'}]}

test('a slow direct trial survives its caller, shares one request and delivers the stored rows',async t=>{
  const release=Promise.withResolvers(),entered=Promise.withResolvers(),keys=[]
  const app=host(t,async(_route,_id,_messages,_purpose,signal,{idempotencyKey})=>{
    keys.push(idempotencyKey)
    entered.resolve()
    signal.addEventListener('abort',()=>release.reject(signal.reason),{once:true})
    await release.promise
    signal.throwIfAborted()
    return {items:[{id:1,translation:'打开'}]}
  })
  await app.turn('first')
  const caller=new AbortController()
  const started=app.batch(args,caller.signal)
  await entered.promise
  await new Promise(resolve=>setImmediate(resolve))
  caller.abort(Error('run_code settled'))
  const receipt=await started
  assert.equal(receipt.state,'running')
  assert.deepEqual(keys,[receipt.resumeBatchId])
  assert.deepEqual(await app.batch(args),receipt)
  await app.turn('follow-up')
  const resume={...args,resumeBatchId:receipt.resumeBatchId}
  assert.deepEqual(await app.batch(resume),receipt)
  assert.deepEqual(await app.status(receipt.resumeBatchId),receipt)
  assert.deepEqual(await app.batch({...resume,rows:[]}),receipt)
  assert.equal((await app.status(receipt.resumeBatchId,'different-session')).state,'no_checkpoint')
  release.resolve()
  assert.equal((await app.jobs.get(receipt.jobId).done).status,'completed')
  const done=await app.status(receipt.resumeBatchId)
  assert.equal(done.generationId,receipt.resumeBatchId)
  assert.deepEqual(done.rows,[{generationRow:1,translation:'打开'}])
  assert.deepEqual(await app.batch(resume),{generationId:done.generationId,model:done.model,rows:done.rows})
  assert.equal(keys.length,1)
  assert.equal(app.jobs.size,1)
})

test('inspecting an ambiguous managed receipt never replays the request',async t=>{
  let count=0
  const app=host(t,async()=>{count++;throw Object.assign(Error('Already registered'),{code:'managed_model_duplicate'})})
  await app.turn('initial')
  const receipt=await app.batch(args)
  assert.equal((await app.jobs.get(receipt.jobId).done).status,'failed')
  await app.turn('check')
  const status=await app.status(receipt.resumeBatchId)
  assert.equal(status.state,'held')
  assert.equal(status.reason,'managed_model_duplicate')
  assert.equal(status.remaining,1)
  assert.deepEqual(await app.batch({...args,rows:[],resumeBatchId:receipt.resumeBatchId}),status)
  app.inline()
  await assert.rejects(app.batch({...args,resumeBatchId:receipt.resumeBatchId}),{code:'managed_model_duplicate'})
  assert.equal(count,1)
  assert.equal(app.jobs.size,1)
})

test('reading an incomplete trial in the same turn does not notify a second failure',async t=>{
  let calls=0
  const app=host(t,async()=>{calls++;return {items:[],partialReason:'settled'}})
  app.inline()
  await app.turn('first')
  const receipt=await app.batch(args)
  assert.equal(receipt.state,'incomplete')
  assert.deepEqual(await app.batch({...args,resumeBatchId:receipt.resumeBatchId}),receipt)
  assert.equal(calls,1)
  assert.equal(app.jobs.size,1)
})

test('a user cancellation stops detached work and a fast batch keeps its inline result',async t=>{
  const release=Promise.withResolvers()
  const app=host(t,async(_route,_id,_messages,_purpose,signal)=>{
    await release.promise
    signal.throwIfAborted()
    return {items:[{id:1,translation:'打开'}]}
  })
  await app.turn('stop')
  const receipt=await app.batch(args)
  app.events['session/event']({id:'trial'},{type:'turn/end',data:{reason:{kind:'aborted'}}})
  release.resolve()
  assert.equal((await app.jobs.get(receipt.jobId).done).status,'killed')
  assert.equal((await app.status(receipt.resumeBatchId)).translated,0)
  app.inline()
  await app.turn('new')
  const quick=await app.batch(args)
  assert.deepEqual(quick.rows,[{generationRow:1,translation:'打开'}])
  assert.ok(quick.generationId)
})

test('read-only mode keeps receipt lookup available without starting another translation',async t=>{
  let calls=0
  const app=host(t,async()=>{calls++;return {items:[{id:1,translation:'打开'}]}})
  app.inline()
  await app.turn('first')
  const done=await app.batch(args)
  app.readOnly()
  await app.turn('after-mode-change')
  await assert.rejects(app.batch(args),/只读模式/)
  assert.equal((await app.status(done.generationId)).state,'completed')
  assert.equal(calls,1)
  assert.equal(app.jobs.size,1)
})
