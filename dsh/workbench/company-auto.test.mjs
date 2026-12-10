import test from 'node:test'
import assert from 'node:assert/strict'
import {companyModelRuntime,verifiedModelCapacities} from './company-auto.mjs'

test('Auto uses verified common route capacities and refreshes after account or route changes',async()=>{
  let response={context_window:1048576,max_output_tokens:393216},calls=0
  const runtime=companyModelRuntime(verifiedModelCapacities,async(url,options)=>{
    calls++
    assert.match(url,/\/models$/)
    assert.match(options.headers.Authorization,/Bearer fixture/)
    return {ok:true,json:async()=>({data:[{id:'auto',...response}]})}
  })
  assert.deepEqual(runtime.profile().models.map(m=>[m.contextWindow,m.maxTokens]),[[262144,131072]])
  await Promise.all([runtime.refresh(()=> 'fixture-one'),runtime.refresh(()=> 'fixture-one')])
  assert.equal(calls,1)
  assert.equal(runtime.profile().models[0].maxTokens,393216)
  await runtime.refresh(()=> 'fixture-one')
  assert.equal(calls,1)
  response={context_window:262144,max_output_tokens:131072}
  await runtime.refresh(()=> 'fixture-two')
  assert.equal(calls,2)
  assert.equal(runtime.profile().models[0].contextWindow,262144)
  assert.equal(runtime.revision,2)
})

test('an unavailable or malformed catalog keeps the verified fallback rather than inventing a capacity',async()=>{
  for(const reply of [{ok:false},{ok:true,json:async()=>({data:[{id:'auto',context_window:'big',max_output_tokens:1}]})}]){
    const runtime=companyModelRuntime(verifiedModelCapacities,async()=>reply)
    await runtime.refresh(()=> 'fixture')
    assert.equal(runtime.profile().models[0].maxTokens,131072)
    assert.equal(runtime.revision,0)
  }
})
