import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import test from 'node:test'
import {createManagedModels,managedModelOrigin} from './managed-models.mjs'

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
