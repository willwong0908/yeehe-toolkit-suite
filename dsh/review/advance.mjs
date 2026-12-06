import {setTimeout as delay} from 'node:timers/promises'

// One driver per run owns all these packet IDs, across languages and review stages.
export const parallelBatches = 4

export async function advanceReview(initial, {runId, judge, next, signal}) {
  let current=initial
  let submitted=0
  const active=new Map()
  const controller=new AbortController()
  const workSignal=signal ? AbortSignal.any([signal,controller.signal]) : controller.signal
  function dispatch(packet) {
    const id=packet.packetId
    const work=Promise.resolve().then(()=> {
      workSignal.throwIfAborted()
      return judge(packet,workSignal)
    }).then(result=>{
      if(result.state==='submitted') submitted+=result.count
      else if(result.state!=='execution_failed') throw Error('审校模型未提交批次结果。')
    }).catch(error=>controller.abort(error)).finally(()=>active.delete(id))
    active.set(id,work)
  }
  try {
    for (;;) {
      workSignal.throwIfAborted()
      if(runId && current.runId && current.runId!==runId)throw Error('审校批次与请求的任务不匹配，已停止推进。')
      if (current.state==='packet') {
        runId=current.runId
        if(!current.route || !runId) return await judge(current,workSignal)
        dispatch(current)
        if(active.size===parallelBatches) await Promise.race(active.values())
      } else if (current.state==='waiting' && runId) {
        if (!current.tasks.some(t=>['pending','running','recovering'].includes(t.status))) {
          await Promise.all(active.values())
          workSignal.throwIfAborted()
          return {...current,state:'finished',runId,submitted}
        }
        await delay(120,undefined,{signal:workSignal})
      } else {
        return current
      }
      workSignal.throwIfAborted()
      // An older worker may still hand back a packet it was asked to skip.
      // Wait for its existing request and refresh without calling the model twice.
      for (;;) {
        const inFlight=[...active.keys()]
        current=await next(runId,inFlight)
        workSignal.throwIfAborted()
        if(current.state!=='packet' || !inFlight.includes(current.packetId) || current.runId!==runId) break
        await active.get(current.packetId)
        workSignal.throwIfAborted()
      }
    }
  } catch(error) {
    throw workSignal.aborted ? workSignal.reason : error
  } finally {
    controller.abort()
    await Promise.all(active.values())
  }
}
