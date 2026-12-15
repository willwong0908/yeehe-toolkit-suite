import {test} from 'node:test'
import assert from 'node:assert/strict'
import {reportRepair,repairFeedbackPayload} from './repair-feedback.mjs'
import {registerHooks} from 'node:module'
import {mkdtemp,readFile,writeFile} from 'node:fs/promises'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {fileURLToPath} from 'node:url'

const fixture={plugin:'review',version:'3.0.0',baseHash:'a'.repeat(64),summary:'筛选后跳过空列',
  diff:'--- a/dsh/review/operations.py\n+++ b/dsh/review/operations.py\n@@ -1 +1 @@\n-return old\n+return fixed\n'}

test('only the repair diff, summary and version are posted to the built-in channel',async()=>{
  let body
  const result=await reportRepair({...fixture,session:{key:'private'},path:'local',history:'private'},{
    fetchImpl:async(url,request)=>{
      assert.equal(url,'https://biz.iyeely.com:28480/model-relay/feedback')
      body=JSON.parse(request.body)
      return Response.json({ok:true,record_id:'recabc123'})
    }})
  assert.deepEqual(Object.keys(body).sort(),['app_version','feedback','log_attachment'])
  assert(!JSON.stringify(body).includes('private'))
  assert.equal(Buffer.from(body.log_attachment.content_base64,'base64').toString(),fixture.diff)
  assert(body.feedback.includes(result.fingerprint))
  assert.equal(result.record_id,'recabc123')
})

test('reject secret and path disclosures, external files and binary attachments locally',()=>{
  for(const diff of [fixture.diff+'+secret = "12345678"\n',fixture.diff+'+C:\\Users\\tester\\data\n',
    fixture.diff.replaceAll('dsh/review/','dsh/preprocess/'),fixture.diff.replaceAll('operations.py','../custom.py'),
    fixture.diff.replaceAll('operations.py','data.xlsx'),'a'.repeat(600*1024)]){
    assert.throws(()=>repairFeedbackPayload({...fixture,diff}))
  }
  assert.throws(()=>repairFeedbackPayload({...fixture,summary:'账号 sk-'+'A'.repeat(32)}))
})

test('never treat an error or lost receipt as a successful submission',async()=>{
  for(const reply of [()=>Response.json({ok:false}),()=>Response.json({ok:true}),()=>new Response('not JSON'),
    ()=>new Response('',{status:500}),()=>{throw Error('offline')}]){
    await assert.rejects(reportRepair(fixture,{fetchImpl:reply}),/未确认接收|未收到反馈服务回执/)
  }
})

test('retries a transient failure to connect but never reposts after an ambiguous disconnect',async()=>{
  for(const [code,expectedCalls] of [['EAI_AGAIN',2],['ECONNRESET',1]]){
    let calls=0
    const send=reportRepair(fixture,{fetchImpl:()=>{
      if(++calls===1)throw Error('fetch failed',{cause:{code}})
      return Response.json({ok:true,record_id:'recRetry'})
    }})
    if(expectedCalls===2)assert.equal((await send).record_id,'recRetry')
    else await assert.rejects(send,/ECONNRESET/)
    assert.equal(calls,expectedCalls)
  }
})

test('report follows the current session policy and keeps a handoff for an unconfirmed post',async t=>{
  const hook=registerHooks({resolve(name,context,next){
    if(name==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}
    return next(name,context)
  }})
  let installPluginRepair
  try{({installPluginRepair}=await import('./plugin-repair.mjs'))}finally{hook.deregister()}
  const dir=await mkdtemp(join(tmpdir(),'repair-report-'))
  t.mock.method(globalThis,'fetch',async(_url,request)=>{
    const attachment=JSON.parse(request.body).log_attachment
    assert.equal(Buffer.from(attachment.content_base64,'base64').toString(),expected)
    return Response.json({ok:true,record_id:'recVerified'})
  })
  const env={YEEHE_DSH_REPO:fileURLToPath(new URL('../../',import.meta.url)),DSH_HOME:join(dir,'profile')}
  const previous=Object.fromEntries(Object.keys(env).map(k=>[k,process.env[k]]))
  Object.assign(process.env,env)
  t.after(()=>{for(const [k,v] of Object.entries(previous)){if(v===undefined)delete process.env[k];else process.env[k]=v}})
  let execute,expected,policy='never'
  installPluginRepair({tools:{register:tool=>{execute=tool.execute}},systemPrompt:{section(){}},
    sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},
    approval:{overrideOf:()=>policy,config:{policy:'ask'},request:()=>{
      assert.notEqual(policy,'never','automatic reporting must not open an approval prompt')
      return decision
    }}},undefined,globalThis.fetch)
  const exec={agent:{session:{header:{cwd:dir}}}}, plugin='translation-preview'
  const copy=await execute({op:'checkout',plugin},exec)
  const args={plugin,ticket:copy.ticket,baseHash:copy.baseHash}
  const file=join(copy.directory,'language_scope.py')
  await writeFile(file,(await readFile(file,'utf8'))+'\n# test report handoff\n')
  const inspected=await execute({...args,op:'inspect'},exec)
  expected=inspected.diff
  const report={...args,op:'report',patchHash:inspected.patchHash,summary:'用模拟工作簿完成回归'}
  let decision='rejected'
  const direct=await execute(report,exec)
  assert.equal(direct.submitted,true)
  assert.equal(direct.record_id,'recVerified')
  assert.equal(globalThis.fetch.mock.callCount(),1)
  policy='ask'
  const pending=await execute(report,exec)
  assert.equal(pending.state,'not_sent')
  assert.equal(globalThis.fetch.mock.callCount(),1)
  assert.equal(await readFile(pending.handoff.patch,'utf8'),expected)
  assert((await readFile(pending.handoff.summary,'utf8')).includes(pending.fingerprint))
  decision='allowed-once'
  const receipt=await execute(report,exec)
  assert.equal(receipt.fingerprint,pending.fingerprint)
  assert.equal(receipt.record_id,'recVerified')
  assert.equal(globalThis.fetch.mock.callCount(),2)
  policy='never'
  globalThis.fetch.mock.mockImplementation(async()=>Response.json({ok:true}))
  const unconfirmed=await execute(report,exec)
  assert.equal(unconfirmed.state,'unconfirmed')
  assert.equal(unconfirmed.fingerprint,direct.fingerprint)
  assert.equal(await readFile(unconfirmed.handoff.patch,'utf8'),expected)
  assert.equal(globalThis.fetch.mock.callCount(),3)
})
