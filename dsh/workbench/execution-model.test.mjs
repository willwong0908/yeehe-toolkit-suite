import assert from 'node:assert/strict'
import test from 'node:test'
import {requestExecutionJson} from './execution-model.mjs'
import {batchFailureReason} from './batch-trace.mjs'
import {gatewayHoldCodes} from './managed-models.mjs'

const auto={provider:'yeehe-auto',model:'auto'}
const messages=[{role:'user',content:'fixture'}]

test('Auto requests inherit verified model ceilings while custom explicit budgets stay scoped',async t=>{
  const deadlines=[]
  t.mock.method(AbortSignal,'timeout',duration=>{
    deadlines.push(duration)
    return new AbortController().signal
  })
  const sent=[]
  const llm={async *stream(opts){
    sent.push(opts.maxTokens)
    yield {type:'text-delta',text:'{"items":[]}'}
    yield {type:'finish',reason:{kind:'stop'}}
  }}
  for(const [route,purpose] of [
    [auto,'yeehe-review'],[{...auto,maxTokens:8192},'yeehe-translation'],
    [{...auto,maxTokens:32768},'yeehe-review'],[{...auto,maxTokens:2048},'yeehe-review'],[{provider:'personal',model:'x',maxTokens:8192},'yeehe-review'],
    [auto,'yeehe-translation-style']
  ]) await requestExecutionJson(llm,route,'s',messages,purpose)
  assert.deepEqual(sent,[undefined,8192,32768,2048,8192,undefined])
  assert.deepEqual(deadlines,[600000,600000,600000,600000,600000,180000])
})

test('native pi-ai length finish is classified before parsing and retains the visible prefix',async()=>{
  const prefix='{"items":[1,'
  const llm={async *stream(){
    yield {type:'text-delta',text:prefix}
    yield {type:'finish',reason:{kind:'max-tokens'}}
  }}
  await assert.rejects(requestExecutionJson(llm,auto,'s',messages,'yeehe-review'),
    e=>e.finishReason==='length' && e.modelReply===prefix && batchFailureReason(e)==='output_limit')
})

test('recoverable native idle timeout preserves complete rows; explicit stop wins',async()=>{
  const prefix='{"items":[1,'
  const abort=new AbortController()
  let calls=0
  const llm={async *stream(){
    calls++
    yield {type:'text-delta',text:prefix}
    yield {type:'finish',reason:{kind:'error',failure:{code:'TIMEOUT'}}}
  }}
  await assert.rejects(requestExecutionJson(llm,auto,'s',messages,'yeehe-review',abort.signal),
    e=>e.modelReply===prefix && batchFailureReason(e)==='timeout')
  abort.abort()
  await assert.rejects(requestExecutionJson(llm,auto,'s',messages,'yeehe-review',abort.signal),
    e=>e===abort.signal.reason && !('modelReply' in e))
  assert.equal(calls,1)
})

test('stop during generation aborts the native request and cannot commit buffered results',async()=>{
  const run=new AbortController()
  const llm={async *stream(options){
    yield {type:'text-delta',text:'{"items":[1]}'}
    run.abort()
    assert.equal(options.signal.aborted,true)
    yield {type:'finish',reason:{kind:'aborted'}}
  }}
  await assert.rejects(requestExecutionJson(llm,auto,'s',messages,'yeehe-review',run.signal),
    e=>e===run.signal.reason && !('modelReply' in e))
})

test('deadline keeps the last complete reply private even if the adapter throws ABORTED',async t=>{
  const deadline=new AbortController()
  t.mock.method(AbortSignal,'timeout',()=>deadline.signal)
  const llm={async *stream(){
    yield {type:'text-delta',text:'{"items":[1]}'}
    deadline.abort()
    throw Object.assign(Error('adapter aborted'),{code:'ABORTED'})
  }}
  await assert.rejects(requestExecutionJson(llm,auto,'s',messages,'yeehe-review'),error=>
    batchFailureReason(error)==='timeout' && error.parsed.items[0]===1 &&
    error.modelReply==='{"items":[1]}' && !JSON.stringify(error).includes('items'))
})

test('interrupted native streams preserve only model output and never recover provider cancellation',async()=>{
  const prefix='{"context_requests":[],"items":[1,'
  for(const code of ['STREAM_CLOSED','TRANSPORT','ABORTED']){
    const llm={async *stream(){
      yield {type:'text-delta',text:prefix}
      yield {type:'finish',reason:{kind:code==='ABORTED'?'aborted':'error',failure:{code,message:'private fixture'}}}
    }}
    await assert.rejects(requestExecutionJson(llm,auto,'s',messages,'yeehe-review'),error=>
      !error.message.includes('private fixture') && (code==='ABORTED'
        ? error.name==='AbortError' && !Object.hasOwn(error,'modelReply')
        : error.finishReason==='stream_interrupted' && error.modelReply===prefix))
  }
})

test('native routes pause all packets on definite auth or quota failures',async()=>{
  for(const [route,code,hold] of [
    [auto,'AUTH','managed_model_401'],[auto,'MISSING_CREDENTIAL','managed_model_401'],
    [auto,'INVALID_CREDENTIAL','managed_model_401'],[auto,'ACCOUNT_QUOTA','managed_model_429'],
    [auto,'QUOTA','managed_model_429'],[auto,'RATE_LIMIT',undefined],[auto,'PI_AI_ERROR',undefined],
    [{provider:'personal',model:'x'},'AUTH','managed_model_401'],
    [{provider:'deepseek-official',model:'x'},'QUOTA','managed_model_429'],
    [{provider:'personal',model:'x'},'RATE_LIMIT',undefined]
  ]){
    const llm={async *stream(){
      yield {type:'text-delta',text:'{"error":{"message":"private fixture"}}'}
      yield {type:'finish',reason:{kind:'error',failure:{code,message:'private fixture'}}}
    }}
    await assert.rejects(requestExecutionJson(llm,route,'s',messages,'yeehe-review'),error=>
      error.code===hold && gatewayHoldCodes.has(error.code)===Boolean(hold) &&
      batchFailureReason(error)==='request_failed' && !Object.hasOwn(error,'modelReply') &&
      !Object.hasOwn(error,'parsed') && !error.message.includes('private fixture'))
  }
  const llm={async *stream(){throw Object.assign(Error('private fixture'),{code:'INVALID_CREDENTIAL'})}}
  await assert.rejects(requestExecutionJson(llm,auto,'s',messages,'yeehe-review'),{code:'managed_model_401'})
})
