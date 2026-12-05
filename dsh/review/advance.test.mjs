import assert from 'node:assert/strict'
import {test} from 'node:test'
import {advanceReview} from './advance.mjs'

test('one tool call drives all dedicated packets of the selected run, including verification', async()=>{
  const packets=['candidate','candidate','verification'].map((kind,i)=>({state:'packet',runId:'run',packetId:i,kind}))
  const stages=[...packets,{state:'waiting',tasks:[{id:'task',status:'completed'}]}]
  const seen=[]
  const result=await advanceReview(stages.shift(),{
    next:async id=>{assert.equal(id,'run');return stages.shift()},
    judge:async packet=>{seen.push(packet.kind);return {state:'submitted',count:1}},
  })
  assert.deepEqual(seen,['candidate','candidate','verification'])
  assert.equal(result.submitted,3)
  assert.equal(result.state,'finished')
  assert.deepEqual(result.tasks,[{id:'task',status:'completed'}])
})

test('chat judgments are handed to the coordinator with the original messages',async()=>{
  const packet={state:'packet',messages:[{role:'user',content:'batch'}]}
  assert.equal(await advanceReview(packet,{judge:async p=>p}),packet)
})

test('stopping during export waiting interrupts the local poll',async()=>{
  const controller=new AbortController()
  const waiting=advanceReview({state:'waiting',tasks:[{status:'running'}]},{
    runId:'run',signal:controller.signal,next:()=>assert.fail('continued a cancelled run')})
  controller.abort()
  await assert.rejects(waiting,{name:'AbortError'})
})

test('a thrown gateway hold stops the run before the next packet', async () => {
  let judged = 0
  const pending = Object.assign(Error('上一笔用量待核对，网关会拒绝下一批。请勿再次提交同一批次。'), {code:'managed_model_pending'})
  await assert.rejects(advanceReview({state:'packet', runId:'run', packetId:1}, {
    next:async () => assert.fail('continued after a pending gateway hold'),
    judge:async () => {judged++; throw pending},
  }), error => error.code === 'managed_model_pending')
  assert.equal(judged, 1)
})

test('a packet from a different run is never sent to the model',async()=>{
  await assert.rejects(advanceReview({state:'packet',runId:'previous'},{
    runId:'current',judge:()=>assert.fail('ran stale packet')
  }),/不匹配/)
})
