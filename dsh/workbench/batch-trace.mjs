import {AsyncLocalStorage} from 'node:async_hooks'
import {randomUUID} from 'node:crypto'

// The native adapter prepares headers inside the async request. Concurrent
// batches can share a DSH session, so never key this context by session alone.
export function batchFailureReason(error) {
  if (error.finishReason === 'length') return 'output_limit'
  if (error.code === 'model_batch_incomplete') return 'missing_items'
  if (error.code === 'managed_model_settled_incomplete') return 'incomplete'
  if (error.name === 'TimeoutError' || error.code === 'ETIMEDOUT') return 'timeout'
  if (error.name === 'AbortError') return 'cancelled'
  if (typeof error.modelReply === 'string') return 'invalid_json'
  return 'request_failed'
}

export function batchTracing(ctx) {
  const scope = new AsyncLocalStorage()
  ctx.on('llm-pi-ai/request-headers', (request, headers, next) => {
    const trace = scope.getStore()
    if (trace && request.provider === 'yeehe-auto' && request.purpose === trace.purpose)
      headers.set('x-yeehe-batch', trace.header)
    return next()
  }, {global:true})
  return async function traced(route, batch, kind, purpose, call) {
    if (route.provider !== 'yeehe-auto' || !batch) return call()
    const {runId, batchNo, packetId} = batch
    const requestId = randomUUID()
    batch.requestId = requestId
    const header = [kind,runId,batchNo,packetId,requestId].join('/')
    const record = (state) => ctx.logger.info(JSON.stringify({event:'auto_batch', time:new Date().toISOString(),
      kind, runId, batchNo, packetId, requestId, state}))
    record('started')
    try {
      const value = await scope.run({header,purpose}, call)
      record('returned')
      return value
    } catch (error) {
      record(batchFailureReason(error))
      throw error
    }
  }
}
