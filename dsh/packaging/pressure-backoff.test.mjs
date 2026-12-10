import test from 'node:test'
import assert from 'node:assert/strict'
import {autoReplyOutOfRoom, pressureBackoff} from './pressure-backoff.mjs'

test('length-limited Auto summaries defer similar work only within the failed turn and span',async()=>{
  let time = 0, calls = 0
  const agent = {session:{surface:{replaceGeneration:3}}}
  const guard = pressureBackoff(()=>time)
  const truncated = async()=>{calls++; throw Object.assign(Error('truncated'),{code:'MAX_TOKENS'})}
  const run = (tokens, start=5)=>guard.run(agent,{start},tokens,truncated)
  await assert.rejects(run(52000),/truncated/)
  for(const tokens of [52500,53000,54000])assert.equal(await run(tokens),null)
  assert.equal(calls,1)
  await assert.rejects(run(56500),/truncated/)
  agent.session.surface.replaceGeneration++
  await assert.rejects(run(56500),/truncated/)
  await assert.rejects(run(56500,10),/truncated/)
  time += 60000
  await assert.rejects(run(56500,10),/truncated/)
  guard.clear(agent)
  await assert.rejects(run(56500,10),/truncated/)
  assert.equal(calls,6)
})
test('cancellation and transient errors never suppress the next attempt',async()=>{
  const guard=pressureBackoff(), agent={session:{surface:{replaceGeneration:0}}}
  for(const reason of ['cancelled','timeout']){
    await assert.rejects(guard.run(agent,{start:1},52000,async()=>{throw Error(reason)}))
    assert.equal(await guard.run(agent,{start:1},52000,async()=>'done'),'done')
  }
})

test('only main Auto calls clamped down to one token enter native overflow recovery',()=>{
  const auto = {provider:'yeehe-auto',model:'auto'}, model = {maxTokens:8192}
  const clamp = (_model, context, _requested)=>context.available
  assert.equal(autoReplyOutOfRoom(auto,model,{available:1},clamp),true)
  assert.equal(autoReplyOutOfRoom(auto,model,{available:2},clamp),false)
  for (const extra of [{purpose:'compaction'},{purpose:'session-title'},{maxTokens:1},
                       {provider:'personal'},{model:'custom'}]) {
    assert.equal(autoReplyOutOfRoom({...auto,...extra},model,{available:1},clamp),false)
  }
})
