import {setTimeout as delay} from 'node:timers/promises'

// Once a dedicated route takes over, only its judgments need a model call.
// Keep polling and submitting locally until this run is terminal or needs the chat agent.
export async function advanceReview(initial, {runId, judge, next, signal}) {
  let current=initial
  let submitted=0
  for (;;) {
    signal?.throwIfAborted()
    if(runId && current.runId && current.runId!==runId)throw Error('审校批次与请求的任务不匹配，已停止推进。')
    if (current.state==='packet') {
      const result=await judge(current)
      if (result.state!=='submitted' && result.state!=='execution_failed') return result
      runId=current.runId
      if (!runId) return result
      if (result.state==='submitted') submitted+=result.count
    } else if (current.state==='waiting' && runId) {
      if (!current.tasks.some(t=>['pending','running','recovering'].includes(t.status))) {
        return {...current,state:'finished',runId,submitted}
      }
      await delay(250,undefined,{signal})
    } else {
      return current
    }
    current=await next(runId)
  }
}
