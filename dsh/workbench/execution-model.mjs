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
  const system=messages.filter(m=>m.role==='system').map(m=>m.content).join('\n\n')
  const content=messages.filter(m=>m.role!=='system').map(m=>{
    if(m.role!=='user'||typeof m.content!=='string') throw Error('任务请求内容格式无效。')
    return {role:'user',content:[{type:'text',text:m.content}]}
  })
  const deadline=AbortSignal.timeout(180_000)
  const options={...selection,sessionId,system,messages:content,purpose,
    signal:signal?AbortSignal.any([signal,deadline]):deadline}
  let text='',finish
  for await(const chunk of llm.stream(options)){
    if(chunk.type==='text-delta') text+=chunk.text
    if(chunk.type==='finish') finish=chunk.reason
  }
  const reason=finish?.kind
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
  if(reason!=='stop'){
    const error=Object.assign(Error('执行模型未完整返回结果（'+(reason||'连接中断')+'）。'),{finishReason:reason})
    if(text.trim())Object.defineProperty(error,'modelReply',{value:text})
    if(usable)error.parsed=usable
    throw error
  }
  if(usable)return usable
  throw Object.defineProperty(Error('执行模型返回了无效 JSON。'),'modelReply',{value:text})
}
