import test from 'node:test'
import assert from 'node:assert/strict'
import {replyOutOfRoom, noReplyFailure, pressureBackoff} from './pressure-backoff.mjs'
import {pressureBudget,summaryBudget,compactWithRecovery} from './context-budget.mjs'

test('length-limited summaries defer similar work only within the failed turn and span',async()=>{
  let time = 0, calls = 0
  const agent = {session:{surface:{replaceGeneration:3}}}
  const guard = pressureBackoff(()=>time)
  const truncated = async()=>{calls++; throw Object.assign(Error('truncated'),{code:'MAX_TOKENS'})}
  const run = (tokens, start=5)=>guard.run(agent,{start},tokens,truncated,'provider/model',65536)
  await assert.rejects(run(52000),/truncated/)
  for(const tokens of [52500,53000,54000])assert.equal(await run(tokens),null)
  assert.equal(calls,1)
  assert.equal(await run(56500),null)
  agent.session.surface.replaceGeneration++
  await assert.rejects(run(56500),/truncated/)
  await assert.rejects(run(56500,10),/truncated/)
  time += 60000
  assert.equal(await run(56500,10),null)
  guard.clear(agent)
  await assert.rejects(run(56500,10),/truncated/)
  assert.equal(calls,4)
})
test('cancellation and transient errors never suppress the next attempt',async()=>{
  const guard=pressureBackoff(), agent={session:{surface:{replaceGeneration:0}}}
  for(const reason of ['cancelled','timeout']){
    await assert.rejects(guard.run(agent,{start:1},52000,async()=>{throw Error(reason)}))
    assert.equal(await guard.run(agent,{start:1},52000,async()=>'done'),'done')
  }
})

test('only main pi-ai calls clamped down to one token enter native overflow recovery',()=>{
  const auto = {provider:'yeehe-auto',model:'auto'}, model = {maxTokens:8192}
  const clamp = (_model, context, _requested)=>context.available
  assert.equal(replyOutOfRoom(auto,model,{available:1},clamp),true)
  assert.equal(replyOutOfRoom(auto,model,{available:2},clamp),false)
  assert.equal(replyOutOfRoom({provider:'personal',model:'custom'},model,{available:1},clamp),true)
  for (const extra of [{purpose:'compaction'},{purpose:'session-title'},{maxTokens:1}]) {
    assert.equal(replyOutOfRoom({...auto,...extra},model,{available:1},clamp),false)
  }
})

test('already-billed reasoning-only length stops have a non-retryable visible failure',()=>{
  const message={stopReason:'length',content:[{type:'thinking',thinking:'…'}]}
  assert.equal(noReplyFailure(message).failure.code,'YEEHE_MODEL_REPLY_TRUNCATED')
  for(const block of [{type:'text',text:'partial'},{type:'toolCall',name:'tool'}]){
    assert.equal(noReplyFailure({...message,content:[block]}),undefined)
  }
  assert.equal(noReplyFailure({...message,stopReason:'stop'}),undefined)
})

test('pressure and summary budgets fit each model including oversized output reservations',()=>{
  for(const [window,output,expectedTrigger,expectedSummary] of [
    [4096,4096,1536,4096], [8192,2048,5120,2048], [65536,8192,45875,8192], [131072,4096,91750,4096]
  ]) {
    const {pressureBudgetTokens}=pressureBudget(window,output,8192)
    assert.equal(Math.floor(Math.min(window*.7,pressureBudgetTokens)),expectedTrigger)
    assert.equal(summaryBudget(2147483647,{context:{contextWindow:window},defaultMaxTokens:output}),expectedSummary)
  }
})


test('a truncated summary retries one smaller balanced prefix and stops after a second failure',async()=>{
  const range={start:1,end:4},session={surface:{nodes:[1,2,3,4]}}
  const measurement={totalTokens:4000,nodes:session.surface.nodes.map(seq=>({seq,tokens:1000}))}
  let calls=[]
  const select=(_session,_measurement,retain)=>{assert.equal(retain,2000);return {start:1,end:2}}
  const fail=()=>{throw Object.assign(Error('length'),{code:'MAX_TOKENS'})}
  const value=await compactWithRecovery(range,session,measurement,select,async r=>{
    calls.push(r);if(r.end===4)fail();return 'summary'
  })
  assert.equal(value,'summary')
  assert.deepEqual(calls,[range,{start:1,end:2}])
  calls=[]
  await assert.rejects(compactWithRecovery(range,session,measurement,select,async r=>{calls.push(r);fail()}),/length/)
  assert.equal(calls.length,2)
  assert.equal(summaryBudget(2147483647,{maxOutputTokens:131072,defaultMaxTokens:8192}),131072)
})
