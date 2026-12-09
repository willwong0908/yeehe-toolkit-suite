export async function validateExecutionSelection(llm,selection) {
  if(selection===null)return null
  const {provider,model,reasoningEffort}=selection??{}
  if(typeof provider!=='string'||!provider.trim()||typeof model!=='string'||!model.trim())
    throw Error('请选择有效的模型。')
  const route={provider,model}
  if(reasoningEffort!==undefined){
    if(typeof reasoningEffort!=='string'||!reasoningEffort.trim())throw Error('请选择有效的推理等级。')
    route.reasoningEffort=reasoningEffort
  }
  // DSH validates against the adapter for this exact provider/model. Persist
  // only explicit choices so a model-default choice follows future defaults.
  await llm.resolveCallConfig(route)
  return route
}

// These calls use DSH's registered adapter and credential resolution. Only the
// current batch and its evidence belong to a specialist's request.
export async function requestExecutionJson(llm,selection,sessionId,messages,purpose,signal) {
  signal?.throwIfAborted()
  const system=messages.filter(m=>m.role==='system').map(m=>m.content).join('\n\n')
  const content=messages.filter(m=>m.role!=='system').map(m=>{
    if(m.role!=='user'||typeof m.content!=='string') throw Error('任务请求内容格式无效。')
    return {role:'user',content:[{type:'text',text:m.content}]}
  })
  const batch = purpose==='yeehe-review' || purpose==='yeehe-translation'
  // Native pi-ai already watches stream inactivity. A healthy, actively
  // streaming workbook batch may take longer than an ordinary tool call.
  const deadline=AbortSignal.timeout(batch ? 10*60_000 : 180_000)
  // The immutable company profile materializes its 8192 chat default in
  // saved routes. Change only the wire request, preserving run identity for
  // resume and letting pi-ai clamp output to the actual remaining context.
  const autoBatch=batch && selection.provider==='yeehe-auto' && selection.model==='auto' &&
    (selection.maxTokens===undefined || selection.maxTokens===8192)
  const options={...selection,...(autoBatch && {maxTokens:32768}),sessionId,system,messages:content,purpose,
    signal:signal?AbortSignal.any([signal,deadline]):deadline}
  let text='',finish,streamError
  try{
    for await(const chunk of llm.stream(options)){
      if(chunk.type==='text-delta') text+=chunk.text
      if(chunk.type==='finish') finish=chunk.reason
    }
  }catch(error){streamError=error}
  // Some adapters throw on abort, others yield an in-band aborted finish.
  // Never recover a cancelled run. A timeout may have complete rows in flight.
  signal?.throwIfAborted()
  const code=finish?.failure?.code || streamError?.code
  const timedOut=deadline.aborted || code==='TIMEOUT' || code==='ETIMEDOUT' || streamError?.name==='TimeoutError'
  const interrupted=batch && Boolean(text.trim()) && (
    ['STREAM_CLOSED','TRANSPORT','ECONNRESET','ERR_STREAM_PREMATURE_CLOSE'].includes(code) || (!finish && !streamError))
  if(!timedOut){
    if(finish?.kind==='aborted' || code==='ABORTED' || streamError?.name==='AbortError')
      throw new DOMException('模型请求已中止。','AbortError')
    // Both native Messages and pi-ai report these provider-neutral codes.
    // Failed credentials or a depleted account affect every outstanding row.
    const auto=selection.provider==='yeehe-auto' && selection.model==='auto'
    if(['AUTH','INVALID_CREDENTIAL','MISSING_CREDENTIAL'].includes(code))
      throw Object.assign(Error(auto?'公司 Auto 鉴权失败，请检查公司登录后续跑。':'所选模型鉴权失败，请检查提供方凭据和模型权限后续跑。'),{code:'managed_model_401'})
    if(code==='ACCOUNT_QUOTA' || code==='QUOTA')
      throw Object.assign(Error(auto?'公司 Auto 额度已用尽，恢复额度后可续跑。':'所选模型额度已用尽，恢复额度后可续跑。'),{code:'managed_model_429'})
    // Native transport/provider errors can contain an error envelope. It is
    // not model output and must never enter the JSON formatter or row writer.
    if(!interrupted && (finish?.kind==='error' || streamError?.failure))
      throw Error('执行模型请求失败，请检查所选模型的服务状态。')
  }
  if(streamError && !timedOut && !interrupted)throw streamError
  const reason=interrupted?'stream_interrupted':finish?.kind==='max-tokens'?'length':finish?.kind
  const clean=text.trim().replace(/^```(?:json)?\s*([\s\S]*?)\s*```$/i,'$1')
  let usable
  if(clean){
    try{
      const result=JSON.parse(clean)
      if(result&&typeof result==='object'&&!Array.isArray(result))usable=result
    }catch{}
  }
  // A direct chat or style call is not the managed ledger. Non-stop output
  // stays a failure so truncated JSON is not saved as success. The text is
  // kept for batch recovery, which may still request only the missing rows.
  if(timedOut || reason!=='stop'){
    const error=timedOut ? new DOMException('等待模型回复超时。','TimeoutError') :
      Object.assign(Error('执行模型未完整返回结果（'+(reason||'连接中断')+'）。'),{finishReason:reason})
    if(text.trim())Object.defineProperty(error,'modelReply',{value:text})
    if(usable)Object.defineProperty(error,'parsed',{value:usable})
    throw error
  }
  if(usable)return usable
  throw Object.defineProperty(Error('执行模型返回了无效 JSON。'),'modelReply',{value:text})
}
