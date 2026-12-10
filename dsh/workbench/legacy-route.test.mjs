import assert from 'node:assert/strict'
import test from 'node:test'
import {registerHooks} from 'node:module'

test('detached Auto keeps explicit limits and only inherits when no cap is saved',async t=>{
  t.mock.method(globalThis,'fetch',async()=>({ok:true,json:async()=>({
    data:[{id:'auto',context_window:1048576,max_output_tokens:393216}]
  })}))
  const hooks=registerHooks({resolve(name,context,next){
    if(name==='@deepseek-ai/dsh-credentials')return {
      url:'data:text/javascript,export const credentialRef = id => id',shortCircuit:true}
    return next(name,context)
  }})
  let legacyRoute
  try{({legacyRoute}=await import('./legacy-route.mjs'))}finally{hooks.deregister()}
  const ctx={credentials:{resolve:async()=>({value:'fixture-key'})},llm:{
    resolveModelInfo:async()=>({maxOutputTokens:393216})
  }}
  const auto={provider:'yeehe-auto',model:'auto'}
  for(const maxTokens of [8192,32768,undefined]){
    const route=await legacyRoute(ctx,{...auto,maxTokens})
    assert.equal(route.maxTokens,maxTokens??393216)
  }
})
