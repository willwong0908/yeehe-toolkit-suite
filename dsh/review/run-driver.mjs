import {setTimeout as delay} from 'node:timers/promises'

// A tool invocation may time out before a model finishes. Ownership belongs
// to the review run, so subsequent polls share the same model request.
export function runDriver(waitMs=15000) {
  const active=new Map()
  function bind(sessionId,runId) {
    const previous=active.get(sessionId)
    if(previous?.id===runId)return previous
    previous?.controller.abort()
    const run={id:runId,controller:new AbortController(),pending:null,jobId:null}
    active.set(sessionId,run)
    return run
  }
  function stop(sessionId,runId) {
    const run=active.get(sessionId)
    if(!run || run.id!==runId)return
    active.delete(sessionId)
    run.controller.abort()
  }
  async function poll(sessionId,runId,work,background) {
    const run=active.get(sessionId)
    if(!run || run.id!==runId)throw Error('请使用本次 start 返回的 runId 推进审校。')
    if(run.jobId)return {state:'background',runId,jobId:run.jobId}
    // Store settled failures too, in case the last caller had already returned.
    const pending=run.pending??=Promise.resolve().then(()=>work(run.controller.signal)).then(value=>({value}),error=>({error}))
    const timer=new AbortController()
    let outcome
    try {
      outcome=await Promise.race([pending,delay(waitMs,null,{signal:timer.signal})])
    } finally {timer.abort()}
    if(run.controller.signal.aborted)throw Error('本次审校已停止。重新审校时请先准备并启动新任务。')
    if(!outcome){
      run.jobId??=background(pending)
      return {state:'background',runId,jobId:run.jobId}
    }
    if(run.pending===pending)run.pending=null
    if(outcome.error)throw outcome.error
    return outcome.value
  }
  return {bind,poll,stop,current:id=>active.get(id)?.id,
    close(){for(const [id,run] of active)stop(id,run.id)}}
}

export function sameReviewModel(a,b) {
  return a?.provider===b?.provider && a?.model===b?.model &&
    a?.reasoningEffort===b?.reasoningEffort && a?.maxTokens===b?.maxTokens
}
