import assert from 'node:assert/strict'
import test from 'node:test'
import {randomUUID} from 'node:crypto'
import {setImmediate} from 'node:timers/promises'
import {batchTracing} from './batch-trace.mjs'

test('overlapping Auto requests retain their own batch and leave native chat and personal routes alone',async()=>{
  let hook
  const logs=[]
  const traced=batchTracing({on:(_,cb)=>{hook=cb},logger:{info:line=>logs.push(JSON.parse(line))}})
  const header=(provider,purpose)=>{
    const headers=new Headers()
    return hook({provider,purpose},headers,()=>headers).get('x-yeehe-batch')
  }
  const runId=randomUUID()
  await Promise.all(['translation','review'].map(async(kind,i)=>{
    const batch={runId,batchNo:i+1,packetId:randomUUID()}, purpose='yeehe-'+kind
    await traced({provider:'yeehe-auto'},batch,kind,purpose,async()=>{
      await setImmediate()
      assert.equal(header('yeehe-auto',purpose),[kind,runId,i+1,batch.packetId,batch.requestId].join('/'))
      assert.equal(header('yeehe-auto',undefined),null)
      assert.equal(header('other',purpose),null)
    })
  }))
  assert.equal(header('yeehe-auto','yeehe-review'),null)
  assert.equal(logs.length,4)
  assert.equal(new Set(logs.map(row=>row.requestId)).size,2)
})
