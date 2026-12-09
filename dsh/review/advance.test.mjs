import assert from 'node:assert/strict'
import {test} from 'node:test'
import {advanceReview} from './advance.mjs'
import {createManagedModels,gatewayHoldCodes} from '../workbench/managed-models.mjs'

test('one tool call drives all dedicated packets of the selected run, including verification', async()=>{
  const packets=['candidate','candidate','verification'].map((kind,i)=>({state:'packet',runId:'run',packetId:i,kind,route:{model:'fixture'}}))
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

test('four packets share the run window and a fast packet releases its own slot',async()=>{
  const rows=Array.from({length:6},(_,id)=>({state:'packet',runId:'run',packetId:id,route:{model:'fixture'}}))
  const pending=new Map(), started=[], finished=new Set()
  const advance=advanceReview(rows[0],{
    runId:'run',
    next:async(id,inFlight)=>rows.find(p=>!finished.has(p.packetId)&&!inFlight.includes(p.packetId)) ||
      {state:'waiting',tasks:[{status:finished.size===6?'completed':'running'}]},
    judge:async packet=>{
      const id=packet.packetId
      started.push(id)
      await new Promise(resolve=>pending.set(id,resolve))
      finished.add(id)
      return {state:'submitted',count:1}
    }
  })
  const tick=()=>new Promise(resolve=>setImmediate(resolve))
  await tick()
  assert.deepEqual(started,[0,1,2,3])
  pending.get(2)();await tick()
  assert.deepEqual(started,[0,1,2,3,4])
  pending.get(4)();await tick()
  assert.deepEqual(started,[0,1,2,3,4,5])
  for(const id of [3,5,1,0]) pending.get(id)()
  assert.equal((await advance).submitted,6)
})

test('fatal failure stops dispatch and aborts other requests before returning',async()=>{
  const pending=[], stopped=[], reason=Error('account changed')
  const packet=n=>({state:'packet',runId:'run',packetId:n,route:{model:'fixture'}})
  let id=0
  const work=advanceReview(packet(id++),{
    runId:'run',next:async()=>packet(id++),
    judge:(p,signal)=>new Promise((_,reject)=>{
      pending.push(reject)
      signal.addEventListener('abort',()=>{stopped.push(p.packetId);reject(signal.reason)},{once:true})
    })
  })
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal(pending.length,4)
  pending[0](reason)
  await assert.rejects(work,e=>e===reason)
  assert.equal(id,4)
  assert.deepEqual(stopped,[0,1,2,3])
})

test('chat judgments are handed to the coordinator with the original messages',async()=>{
  const packet={state:'packet',messages:[{role:'user',content:'batch'}]}
  assert.equal(await advanceReview(packet,{judge:async p=>p}),packet)
})

test('a worker ignoring inFlight may return the old packet but cannot cause a duplicate request',async()=>{
  const packets=[1,2].map(packetId=>({state:'packet',route:{model:'fixture'},runId:'run',packetId}))
  const finished=new Set(),calls=[]
  const result=await advanceReview(packets[0],{
    runId:'run',
    next:async()=>packets.find(p=>!finished.has(p.packetId))||{state:'waiting',tasks:[{status:'completed'}]},
    judge:async packet=>{
      calls.push(packet.packetId)
      await new Promise(resolve=>setImmediate(resolve))
      finished.add(packet.packetId)
      return {state:'submitted',count:1}
    }
  })
  assert.deepEqual(calls,[1,2])
  assert.equal(result.submitted,2)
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

test('a provider credential or quota refusal stops dispatch beyond the active four review packets',async()=>{
  for(const [status,code] of [[401,'managed_upstream_credentials'],[402,'managed_upstream_quota'],[403,'managed_upstream_credentials']]){
    let calls=0
    const ready=Promise.withResolvers()
    const client=createManagedModels({readSession:async()=>'fixture',request:async(url,{signal})=>{
      if(url.endsWith('/health'))return {ok:true,json:async()=>({service:'yeehe-model-relay',version:1})}
      if(++calls===1){
        await ready.promise
        return {ok:false,status:502,json:async()=>({detail:'模型服务返回 '+status})}
      }
      if(calls===4)ready.resolve()
      return new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}))
    }})
    const packet=id=>({state:'packet',runId:'run',packetId:id,route:{model:'test'}})
    let sequence=1
    const run=advanceReview(packet(1),{
      runId:'run',next:async()=>packet(++sequence),
      judge:async(row,signal)=>{
        try{await client.generate('test','review',[],signal,String(row.packetId));return {state:'submitted',count:1}}
        catch(error){if(gatewayHoldCodes.has(error.code))throw error;return {state:'execution_failed'}}
      }
    })
    await assert.rejects(run,{code})
    assert.equal(calls,4)
    assert.equal(sequence,4)
  }
})
