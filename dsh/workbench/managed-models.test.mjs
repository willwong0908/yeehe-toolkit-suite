import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import test from 'node:test'
import {createManagedModels,gatewayHoldCodes,managedModelOrigin} from './managed-models.mjs'

test('unpublished or unrelated service receives no identity credentials',async()=>{
  for(const reply of [{ok:false,status:401},{ok:true,json:async()=>({service:'monitor',version:1})},
    {ok:true,json:async()=>({service:'yeehe-model-relay',version:2})},{ok:true,json:async()=>{throw SyntaxError()}}]){
    const client=createManagedModels({readKey:()=>assert.fail('credential read before service verification'),
      request:async(url,options)=>{
        assert.equal(url,managedModelOrigin+'/health')
        assert.equal(options.headers?.Authorization,undefined)
        return reply
      }})
    await assert.rejects(client.list('review'),{code:'managed_service_unavailable'})
    await assert.rejects(client.generate('sample','review',[]),{code:'managed_service_unavailable'})
  }
})
test('verified route exchanges credentials only at the gateway session endpoint',async()=>{
  const calls=[]
  const client=createManagedModels({readKey:async()=>'fake-demo-key',request:async(url,options)=>{
    calls.push([url,options.headers?.Authorization])
    const response=[{service:'yeehe-model-relay',version:1},{access_token:'fake-token',expires_in:900},
      {data:[{id:'sample'}]}][calls.length-1]
    return {ok:true,json:async()=>response}
  }})
  assert.deepEqual(await client.list('translation'),['sample'])
  assert.deepEqual(calls,[[managedModelOrigin+'/health',undefined],[managedModelOrigin+'/v1/session','Bearer fake-demo-key'],
    [managedModelOrigin+'/v1/models?purpose=translation','Bearer fake-token']])
})

function relay(onCompletion) {
  return async (url, options) => {
    if (url.endsWith('/health')) return {ok:true, json:async () => ({service:'yeehe-model-relay', version:1})}
    if (url.endsWith('/v1/session')) return {ok:true, json:async () => ({access_token:'session-token', expires_in:900})}
    return onCompletion(url, options)
  }
}

test('401 retry keeps the key and a changed body or batch id does not', async () => {
  const keys = []
  let completions = 0, sessions = 0
  const client = createManagedModels({readKey:async () => 'fake-demo-key', request:async (url, options) => {
    if (url.endsWith('/health')) return {ok:true, json:async () => ({service:'yeehe-model-relay', version:1})}
    if (url.endsWith('/v1/session')) {
      sessions++
      return {ok:true, json:async () => ({access_token:'token-'+sessions, expires_in:900})}
    }
    const key = options.headers['Idempotency-Key']
    keys.push(key)
    if (++completions === 1) return {ok:false, status:401, json:async () => ({detail:'expired'})}
    return {ok:true, json:async () => ({choices:[{finish_reason:'stop', message:{content:'{"ok":true}'}}]})}
  }})
  await client.generate('sample', 'translation', [{role:'user', content:'甲'}], undefined, 'batch-a')
  assert.equal(keys.length, 2)
  assert.equal(keys[0], keys[1])
  assert.equal(sessions, 2)
  await client.generate('sample', 'translation', [{role:'user', content:'乙'}], undefined, 'batch-a')
  await client.generate('sample', 'translation', [{role:'user', content:'甲'}], undefined, 'batch-b')
  assert.equal(new Set(keys).size, 3)
})

test('duplicate registration is not a generic failure and does not mint another key', async () => {
  let completions = 0
  const keys = []
  const client = createManagedModels({readKey:async () => 'fake-demo-key', request:relay(async (_url, options) => {
    keys.push(options.headers['Idempotency-Key'])
    if (++completions === 1) return {ok:true, json:async () => ({choices:[{finish_reason:'stop', message:{content:'{"ok":true}'}}]})}
    return {ok:false, status:409, json:async () => ({detail:'这笔请求已登记，请检查上一笔结果'})}
  })})
  await client.generate('sample', 'translation', [{role:'user', content:'甲'}], undefined, 'batch-a')
  await assert.rejects(
    client.generate('sample', 'translation', [{role:'user', content:'甲'}], undefined, 'batch-a'),
    error => error.code === 'managed_model_duplicate' && /不要换一个新编号/.test(error.message) && /已登记/.test(error.message))
  assert.equal(completions, 2)
  assert.equal(keys[0], keys[1])
})

test('pending upstream state is distinct from a rejected upstream response', async () => {
  const replies = [
    [502, '上游请求状态待核对 abc'],
    [503, '上一笔用量待核对'],
    [502, '上游未返回可计量用量，须核对 abc'],
    [502, '模型服务返回 500（abc）'],
    [502, '模型服务返回 404（abc）'],
    [502, '模型服务返回 429（abc）'],
    [429, '已达到每日额度'],
  ]
  let step = 0
  const client = createManagedModels({readKey:async () => 'fake-demo-key', request:relay(async () => {
    const [status, detail] = replies[step++]
    return {ok:false, status, json:async () => ({detail})}
  })})
  for (const code of ['managed_model_pending', 'managed_model_pending', 'managed_model_pending', 'managed_model_pending']) {
    await assert.rejects(client.generate('sample', 'translation', [{role:'user', content:'甲'+code+step}], undefined, 'batch-'+step),
      error => error.code === code && /请勿再次提交同一批次/.test(error.message) && !/托管模型服务调用失败/.test(error.message))
  }
  await assert.rejects(client.generate('sample', 'translation', [{role:'user', content:'拒绝'}], undefined, 'batch-rejected'),
    error => error.code === 'managed_model_502' && /没有记入待核对/.test(error.message) && /404/.test(error.message))
  await assert.rejects(client.generate('sample','translation',[],undefined,'upstream-rate'),
    error=>error.upstreamStatus===429 && !gatewayHoldCodes.has(error.code))
  await assert.rejects(client.generate('sample','translation',[],undefined,'account-quota'),
    error=>error.code==='managed_model_429' && gatewayHoldCodes.has(error.code))
})

test('a settled length reply keeps its JSON or its raw text for recovery', async () => {
  let mode = 'json'
  const client = createManagedModels({readKey:async () => 'fake-demo-key', request:relay(async () => {
    const content = mode === 'json' ? '{"items":[{"id":"1","translation":"Open"}]}'
      : mode === 'prose' ? '保存 → Save' : mode === 'stop-empty' ? null : ''
    return {ok:true, json:async () => ({choices:[{finish_reason:mode==='stop-empty'?'stop':'length', message:{content}}]})}
  })})
  await assert.rejects(client.generate('sample', 'translation', [{role:'user', content:'甲'}], undefined, 'length-json'),
    error => error.code === 'managed_model_settled_incomplete' && error.parsed.items[0].translation === 'Open' &&
      error.modelReply.includes('Open') && error.billedPartial === true && !gatewayHoldCodes.has(error.code))
  mode = 'prose'
  await assert.rejects(client.generate('sample', 'translation', [{role:'user', content:'乙'}], undefined, 'length-prose'),
    error => error.code === 'managed_model_settled_incomplete' && error.modelReply === '保存 → Save' && error.parsed === undefined && error.billedPartial === true && /不要重新提交/.test(error.message))
  mode = 'empty'
  await assert.rejects(client.generate('sample', 'translation', [{role:'user', content:'丙'}], undefined, 'length-empty'),
    error => error.code === 'managed_model_settled_incomplete' && error.modelReply === undefined && /不要重新提交/.test(error.message))
  mode = 'stop-empty'
  await assert.rejects(client.generate('sample', 'translation', [{role:'user', content:'丁'}], undefined, 'stop-empty'),
    error => error.message === '托管模型未完整返回结果。' && error.code === undefined && !gatewayHoldCodes.has(error.code))
})

test('upstream credential and plan refusals pause the job without blaming the company login',async()=>{
  for(const purpose of ['review','translation']){
    for(const status of [401,402,403]){
      for(const structured of [true,false]){
        const client=createManagedModels({readSession:async()=>'fixture',request:relay(async()=>({
          ok:false,status:502,headers:structured?{'x-yeehe-upstream-status':String(status)}:{},
          json:async()=>({detail:structured?'upstream declined':'模型服务返回 '+status+'（abc）'})
        }))})
        await assert.rejects(client.generate('custom',purpose,[],undefined,'batch'),error=>
          error.code===(status===402?'managed_upstream_quota':'managed_upstream_credentials') &&
          gatewayHoldCodes.has(error.code) && error.gatewayRejected && error.upstreamStatus===status &&
          /上游/.test(error.message) && !/公司登录|当前账号/.test(error.message))
      }
    }
  }
})

test('checkpointed managed replies retain settlement even on a normal stop or malformed JSON',async()=>{
  for(const purpose of ['review','translation']){
    for(const text of ['{"items":[]}','{"items":[','',null]){
      const client=createManagedModels({readSession:async()=>'fixture',request:relay(async()=>({
        ok:true,json:async()=>({choices:[{finish_reason:'stop',message:{content:text}}]})
      }))})
      const result=client.generate('custom',purpose,[],undefined,'batch',{checkpointed:true})
      if(text==='{"items":[]}'){
        const reply=await result
        assert.deepEqual(reply,{items:[]})
        assert.equal(reply.billedPartial,true)
      }else{
        await assert.rejects(result,error=>error.settled && error.billedPartial && error.modelReply===(text??undefined))
      }
    }
  }
})

test('a lost POST receipt holds the batch for either purpose across all company models',async()=>{
  const cases=[
    ()=>{throw Error('connection reset')},
    ()=>({ok:false,status:504,json:async()=>{throw SyntaxError()}}),
    ()=>({ok:true,json:async()=>{throw SyntaxError()}}),
    ()=>({ok:true,json:async()=>({})}),
  ]
  for(const model of ['gemini-3.8-flash','gpt-6.2-sol','claude-sonnet-5-5','doubao-seed-2.0-mini','deepseek','kimi-k3.1-pro','glm-5.3-flash','custom']){
    for(const purpose of ['review','translation']){
      for(const reply of cases){
        const sent=[]
        const client=createManagedModels({readSession:async()=>'fixture',request:relay(async(_url,options)=>{
          sent.push(JSON.parse(options.body))
          return reply()
        })})
        await assert.rejects(client.generate(model,purpose,[],undefined,'batch',{maxTokens:1234}),{code:'managed_model_pending'})
        assert.deepEqual(sent.map(body=>[body.model,body.purpose,body.max_tokens]),[[model,purpose,1234]])
      }
    }
  }
})

test('a tool-call finish exposes an unambiguous batch as settled data without executing commands', async () => {
  let args={items:[{id:1,translation:'Open'}]}
  let calls=1
  const client=createManagedModels({readKey:async()=>'fake-demo-key', request:relay(async()=>({
    ok:true,json:async()=>({choices:[{finish_reason:'tool_calls',message:{content:null,
      tool_calls:Array.from({length:calls},()=>({function:{name:'reply',arguments:JSON.stringify(args)}}))}}]})
  }))})
  const attempt=()=>client.generate('sample','translation',[{role:'user',content:'开'}])
  await assert.rejects(attempt, e=>e.settled && e.parsed?.items[0].translation==='Open')
  calls=2
  await assert.rejects(attempt, e=>e.settled && !e.parsed && !e.modelReply)
  calls=1
  args={command:'echo 1'}
  await assert.rejects(attempt, e=>e.settled && !e.parsed && !e.modelReply)
})

test('calls without a logical batch id do not share an Idempotency-Key', async () => {
  const keys = []
  const client = createManagedModels({readKey:async () => 'fake-demo-key', request:relay(async (_url, options) => {
    keys.push(options.headers['Idempotency-Key'])
    return {ok:true, json:async () => ({choices:[{finish_reason:'stop', message:{content:'{"ok":true}'}}]})}
  })})
  const messages = [{role:'user', content:'同样的学习请求'}]
  await client.generate('sample', 'translation', messages)
  await client.generate('sample', 'translation', messages)
  assert.equal(keys.length, 2)
  assert.notEqual(keys[0], keys[1])
  assert.match(keys[0], /^[0-9a-f-]{36}$/)
})

// Opt-in smoke for the packaged TLS implementation. Stop after the verified
// health response so this test never sends an account key or starts inference.
test('packaged Electron verifies the production relay with the shipped certificate',
  {skip:!process.env.YEEHE_TEST_DESKTOP},()=>{
    const moduleUrl=new URL('./managed-models.mjs',import.meta.url).href
    const probe=`import {createManagedModels} from ${JSON.stringify(moduleUrl)};
      const sentinel=new Error('verified relay');
      const client=createManagedModels({readKey(){throw sentinel}});
      try {await client.list('translation');process.exitCode=1}
      catch(error){if(error!==sentinel)throw error}`
    execFileSync(process.env.YEEHE_TEST_DESKTOP,['--input-type=module','-e',probe],{
      env:{...process.env,ELECTRON_RUN_AS_NODE:'1'},timeout:20000,stdio:'pipe'
    })
  })

test('an explicitly reported different model stops the batch without replay or format recovery',async()=>{
  let calls=0
  const client=createManagedModels({readSession:async()=> 'fixture',request:relay(async()=>{
    calls++
    return {ok:false,status:502,headers:{'x-yeehe-model-mismatch':'1'},
      json:async()=>({detail:'请求 gemini-4-neon，上游返回 gpt-6.1-terra'})}
  })})
  await assert.rejects(client.generate('gemini-4-neon','translation',[],undefined,'same-batch'),error=>
    error.code==='managed_model_mismatch'&&error.settled&&gatewayHoldCodes.has(error.code))
  assert.equal(calls,1)
})
