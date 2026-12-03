import {test} from 'node:test'
import assert from 'node:assert/strict'
import {reportRepair,repairFeedbackPayload} from './repair-feedback.mjs'

const fixture={plugin:'review',version:'3.0.0',baseHash:'a'.repeat(64),summary:'筛选后跳过空列',
  diff:'--- a/dsh/review/operations.py\n+++ b/dsh/review/operations.py\n@@ -1 +1 @@\n-return old\n+return fixed\n'}

test('only the repair diff, summary and version are posted to the built-in channel',async()=>{
  let body
  const result=await reportRepair({...fixture,session:{key:'private'},path:'local',history:'private'},{
    fetchImpl:async(url,request)=>{
      assert.equal(url,'https://yeehe-telemetry.willwong0908.workers.dev/feedback')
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
  for(const reply of [()=>Response.json({ok:false}),()=>new Response('',{status:500}),()=>{throw Error('offline')}]){
    await assert.rejects(reportRepair(fixture,{fetchImpl:reply}),/未确认接收|未收到反馈服务回执/)
  }
})
