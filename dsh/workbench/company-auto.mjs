import {readFileSync} from 'node:fs'
let verified
try{verified=JSON.parse(readFileSync(new URL('./model-capabilities.json',import.meta.url),'utf8'))}
catch(error){
  if(error.code!=='ENOENT')throw error
  verified=JSON.parse(readFileSync(new URL('../../services/model_relay/model-capabilities.json',import.meta.url),'utf8'))
}

// This factory is also embedded into the pinned native adapter.
export function companyModelRuntime(catalog,request=globalThis.fetch){
  const plan=catalog['https://ark.cn-beijing.volces.com/api/plan/v3']['ark-code-latest']
  const fallback=catalog['https://api.deepseek.com']['deepseek-v4-pro']
  const initial={context_window:Math.min(plan.context_window,fallback.context_window),
    max_output_tokens:Math.min(plan.max_output_tokens,fallback.max_output_tokens)}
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
        if(!item||!Number.isSafeInteger(item.context_window)||item.context_window<2||
            !Number.isSafeInteger(item.max_output_tokens)||item.max_output_tokens<1)return
        const next={context_window:item.context_window,max_output_tokens:Math.min(item.context_window,item.max_output_tokens)}
        if(JSON.stringify(next)!==JSON.stringify(limits)){limits=next;revision++}
      }catch(error){if(signal?.aborted)throw error}
      finally{credential=key;until=Date.now()+60000;if(pending===task)pending=undefined}
    })()
    pending=task
    return task.promise
  }
  return {profile,refresh,get revision(){return revision}}
}

const runtime=companyModelRuntime(verified)
export const companyAutoProfile=()=>runtime.profile()
export const refreshCompanyCapacity=(readKey,signal)=>runtime.refresh(readKey,signal)
export {verified as verifiedModelCapacities}
