import {readFileSync} from 'node:fs'
let verified
try{verified=JSON.parse(readFileSync(new URL('./model-capabilities.json',import.meta.url),'utf8'))}
catch(error){
  if(error.code!=='ENOENT')throw error
  verified=JSON.parse(readFileSync(new URL('../../services/model_relay/model-capabilities.json',import.meta.url),'utf8'))
}

// This factory is also embedded into the pinned native adapter.
export function companyModelRuntime(catalog,request=globalThis.fetch){
  const candidates=['https://ark.cn-beijing.volces.com/api/plan/v3','https://api.deepseek.com'].flatMap(base=>Object.values(catalog[base]))
  // Native DSH requires numeric descriptors. These references schedule
  // compaction only; the payload hook leaves default output to the upstream.
  const initial={context_window:Math.max(...candidates.map(m=>m.context_window).filter(Number.isSafeInteger)),
    max_output_tokens:Math.max(...candidates.map(m=>m.max_output_tokens)),pass_through:true}
  let limits=initial, until=0, credential, pending, revision=0
  function profile(){
    return {
      displayName:'译禾',api:'openai-completions',
      baseURL:process.env.YEEHE_AGENT_BRIDGE || 'https://biz.iyeely.com:28480/model-relay/agent/v1',
      apiKeyEnv:'YEEHE_COMPANY_SESSION',maxRequestImageBytes:10*1024*1024,
      models:[{id:'auto',name:'Auto',input:['text','image'],
        contextWindow:limits.context_window,maxTokens:limits.max_output_tokens}],
    }
  }
  async function refresh(readKey,signal){
    let key
    try{key=await readKey()}catch{return}
    if(!key)return
    if(credential===key&&Date.now()<until)return
    if(pending?.key===key)return pending.promise
    const task={key}
    task.promise=(async()=>{
      try{
        const base=profile().baseURL.replace(/\/$/,'')
        const timeout=AbortSignal.timeout(8000)
        const response=await request(base+'/models',{headers:{Authorization:'Bearer '+key},
          signal:signal?AbortSignal.any([signal,timeout]):timeout})
        if(!response.ok)return
        const body=await response.json()
        const item=body.data?.find(m=>m.id==='auto')
        if(!item)return
        const context=item.context_window??item.context_reference
        const output=item.max_output_tokens??item.output_reference
        if(!Number.isSafeInteger(context)||context<2||!Number.isSafeInteger(output)||output<1)return
        const next={context_window:context,max_output_tokens:output,pass_through:item.pass_through===true}
        if(JSON.stringify(next)!==JSON.stringify(limits)){limits=next;revision++}
      }catch(error){if(signal?.aborted)throw error}
      finally{credential=key;until=Date.now()+60000;if(pending===task)pending=undefined}
    })()
    pending=task
    return task.promise
  }
  function payload(value){
    const result={...value,_yeehe_output_policy:'upstream'}
    delete result.max_tokens
    delete result.max_completion_tokens
    return result
  }
  return {profile,refresh,payload,get passThrough(){return limits.pass_through},get revision(){return revision}}
}

const runtime=companyModelRuntime(verified)
export const companyAutoProfile=()=>runtime.profile()
export const refreshCompanyCapacity=(readKey,signal)=>runtime.refresh(readKey,signal)
export {verified as verifiedModelCapacities}
